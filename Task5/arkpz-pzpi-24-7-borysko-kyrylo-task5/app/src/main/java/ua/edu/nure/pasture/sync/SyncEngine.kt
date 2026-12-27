package ua.edu.nure.pasture.sync

import androidx.room.withTransaction
import java.time.Instant
import java.time.ZoneId
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.*
import ua.edu.nure.pasture.storage.*

internal const val AUTH_REQUIRED = "AUTH"
internal const val ACCESS_DENIED = "ACCESS"
internal const val TRY_AGAIN = "TEMPORARY"
internal const val INVALID_COMMAND = "INVALID"
internal const val PROTOCOL_ERROR = "PROTOCOL"
internal const val LOCAL_FILE_ERROR = "LOCAL_FILE"

internal fun operationJson(row: PendingOperation) = JSONObject()
    .put("operation_id", row.operationId).put("resource_id", row.resourceId)
    .put("resource_type", row.kind).put("action", row.action).put("data", JSONObject(row.json)).apply {
        row.baseVersion?.let { put("base_version", it) }
    }

internal data class Receipt(val row: PendingOperation, val status: Int, val body: JSONObject?,
                            val error: String?, val currentVersion: Int?)

internal fun receipts(commands: List<PendingOperation>, response: JSONObject): List<Receipt> {
    val results = response.getJSONArray("results").rows()
    require(results.size == commands.size)
    return commands.zip(results).map { (row, result) ->
        require(result.getString("operation_id") == row.operationId)
        val status = result.getInt("status")
        val body = result.optJSONObject("body")
        val error = result.optJSONObject("error")
        if (status == 200 || status == 201) {
            require(body?.getString("id") == row.resourceId && body.getString("farm_id") == row.farm && body.getInt("version") > 0)
        } else require(error != null)
        Receipt(row, status, body, error?.getString("code"),
            error?.optInt("current_version", -1)?.takeIf { it > 0 })
    }
}

internal fun revision(input: String): Long {
    require(input.matches(Regex("0|[1-9][0-9]{0,18}")))
    return input.toLong()
}

internal class SyncEngine(private val repo: FarmRepository, private val local: OfflineSession,
                          private val authorized: suspend () -> Unit) {
    private val dao = local.dao

    suspend fun run(): Boolean {
        authorized()
        val farms = decoding {
            repo.fetchPages("farms", 100).also { rows -> repo.cache?.save("farms", JSONObject().put("items", JSONArray(rows))) }
                .map { Farm(it.uuid(), it.getString("name"), ZoneId.of(it.getString("timezone")), it.getString("role")) }
        }
        val allowed = farms.map { it.id.toString() }.toSet()
        for (farmId in (dao.pendingFarms(local.scope) + dao.relayFarms(local.scope)).toSet() - allowed) {
            for (row in dao.queue(local.scope, farmId).filter { it.state != "conflict" }) {
                dao.update(row.copy(error = ACCESS_DENIED))
            }
            for (row in dao.relayPending(local.scope, farmId)) dao.markRelay(row.scope, row.farm, row.id, ACCESS_DENIED)
            setError(farmId, ACCESS_DENIED)
        }
        var retry = false
        for (farm in farms) {
            val id = farm.id.toString()
            try {
                val fieldRetry = upload(farm)
                val relayRetry = RelayUpload(local, authorized, repo::relay).send(id)
                val uploadRetry = fieldRetry || relayRetry
                pull(id)
                val checkpoint = checkpoint(id)
                dao.checkpoint(checkpoint.copy(lastSuccess = if (uploadRetry) checkpoint.lastSuccess else System.currentTimeMillis(),
                    error = if (uploadRetry) TRY_AGAIN else null))
                retry = retry || uploadRetry
                // Дані поза журналом (зокрема плани та параметри свіжості) читаються звичайними API.
                warm(farm)
            } catch (error: AuthException) {
                if (error.problem == AuthProblem.UNAUTHORIZED) throw error
                val category = failure(error)
                setError(id, category)
                retry = retry || category == TRY_AGAIN
            }
        }
        return retry
    }

    private suspend fun warm(farm: Farm) {
        suspend fun attempt(block: suspend () -> Unit) {
            try { authorized(); block() }
            catch (error: AuthException) { if (error.problem == AuthProblem.UNAUTHORIZED) throw error }
        }
        attempt { repo.overview(farm) }
        attempt {
            val plans = repo.plans(farm)
            for (plan in plans.take(5)) { authorized(); repo.plan(farm, plan.id) }
        }
    }

    private suspend fun upload(farm: Farm): Boolean {
        val id = farm.id.toString()
        var temporary = false
        // Наступну зміну того самого запису неможливо створити до підтвердження попередньої.
        val commands = dao.queue(local.scope, id).filter { it.state == "queued" }
        for (batch in commands.chunked(20)) {
            authorized()
            val parsed = try {
                decoding { receipts(batch, repo.commands(id, JSONObject().put("operations", JSONArray(batch.map(::operationJson))))) }
            } catch (error: AuthException) {
                if (error.problem == AuthProblem.UNAUTHORIZED) throw error
                val category = failure(error)
                for (row in batch) dao.update(row.copy(error = category,
                    state = if (category == INVALID_COMMAND || category == PROTOCOL_ERROR) "conflict" else row.state))
                temporary = temporary || category == TRY_AGAIN
                continue
            }
            var authLost = false
            for (receipt in parsed) {
                when (receipt.status) {
                    200, 201 -> acknowledge(receipt)
                    401 -> authLost = true
                    403, 404 -> dao.update(receipt.row.copy(error = ACCESS_DENIED))
                    409, 422 -> dao.update(receipt.row.copy(state = "conflict", error = receipt.error,
                        currentVersion = receipt.currentVersion))
                    503, 429 -> {
                        temporary = true
                        dao.update(receipt.row.copy(error = TRY_AGAIN))
                    }
                    else -> dao.update(receipt.row.copy(state = "conflict", error = PROTOCOL_ERROR))
                }
            }
            if (authLost) throw AuthException(AuthProblem.UNAUTHORIZED, 401)
        }
        for (row in dao.queue(local.scope, id).filter { it.state == "photo" }) {
            authorized()
            try {
                val idPhoto = UUID.fromString(requireNotNull(row.photoId))
                val attachment = LocalPhoto(idPhoto, local.photoFile(idPhoto), requireNotNull(row.photoMime),
                    requireNotNull(row.photoSize), requireNotNull(row.photoHash), row.capturedAt?.let(Instant::parse))
                repo.field.upload(farm, UUID.fromString(row.resourceId), attachment)
                local.complete(row)
            } catch (error: AuthException) {
                if (error.problem == AuthProblem.UNAUTHORIZED) throw error
                val category = failure(error)
                temporary = temporary || category == TRY_AGAIN
                dao.update(row.copy(error = category, state = if (category in listOf(INVALID_COMMAND, LOCAL_FILE_ERROR)) "conflict" else row.state))
            }
        }
        return temporary
    }

    private suspend fun acknowledge(receipt: Receipt) {
        val row = receipt.row
        val data = requireNotNull(receipt.body)
        local.database.withTransaction {
            local.merge(SyncObject(local.scope, row.farm, row.kind, row.resourceId,
                data.getInt("version"), 0, false, data.toString()))
            if (row.photoId == null) dao.remove(row) else dao.update(row.copy(state = "photo", error = null))
        }
    }

    private suspend fun pull(farm: String) = decoding {
        val before = checkpoint(farm)
        val watermark = stream("farms/$farm/sync/changes", mapOf("after_revision" to before.objects.toString())) { page, mark, final ->
            val changes = page.getJSONArray("items").rows().map { entry ->
                val payload = entry.getJSONObject("payload")
                val deleted = entry.getString("operation") == "delete"
                val id = entry.uuid("resource_id").toString()
                require(payload.uuid().toString() == id && (deleted || payload.getString("farm_id") == farm))
                SyncObject(local.scope, farm, entry.getString("resource_type"), id,
                    payload.optInt("version", 0), revision(entry.getString("revision")), deleted, payload.toString())
                    .also { require(it.revision > before.objects && it.revision <= mark) }
            }
            local.database.withTransaction {
                for (row in changes) local.merge(row)
                if (final) {
                    require(revision(page.getString("last_revision")) == mark)
                    dao.checkpoint(checkpoint(farm).copy(objects = mark))
                }
            }
        }
        require(watermark >= before.objects && watermark >= before.telemetry)
        if (watermark == before.telemetry) return@decoding
        stream("farms/$farm/measurements", mapOf("after_ingest_revision" to before.telemetry.toString(),
            "until_revision" to watermark.toString()), limit = 500) { page, mark, final ->
            require(mark == watermark && page.getString("mode") == "sync")
            val rows = page.getJSONArray("items").rows().map {
                val position = revision(it.getString("ingest_revision"))
                require(position > before.telemetry && position <= mark)
                measurement(local.scope, farm, it)
            }
            local.database.withTransaction {
                dao.measurements(rows)
                if (final) {
                    require(revision(page.getString("completed_ingest_revision")) == mark)
                    dao.checkpoint(checkpoint(farm).copy(telemetry = mark))
                }
            }
        }
    }

    private suspend fun stream(route: String, initial: Map<String, String>, limit: Int = 100,
                               apply: suspend (JSONObject, Long, Boolean) -> Unit): Long {
        var cursor: String? = null
        var firstMark: Long? = null
        val seen = mutableSetOf<String>()
        do {
            authorized()
            val page = repo.remote(route, mapOf("limit" to limit.toString()) +
                (cursor?.let { mapOf("cursor" to it) } ?: initial))
            val mark = revision(page.getString("watermark"))
            require(firstMark == null || firstMark == mark)
            firstMark = mark
            cursor = if (page.isNull("next_cursor")) null else page.getString("next_cursor")
            cursor?.let { require(it.length in 1..8192 && seen.add(it)) }
            apply(page, mark, cursor == null)
        } while (cursor != null)
        return requireNotNull(firstMark)
    }

    private suspend fun checkpoint(farm: String) = dao.checkpoint(local.scope, farm) ?: SyncCheckpoint(local.scope, farm)

    private suspend fun setError(farm: String, code: String) = dao.checkpoint(checkpoint(farm).copy(error = code))
}

internal fun failure(error: AuthException): String = when {
    error.problem == AuthProblem.UNAUTHORIZED -> AUTH_REQUIRED
    error.status == 403 || error.status == 404 -> ACCESS_DENIED
    error.problem == AuthProblem.NETWORK || error.status == 410 || error.status == 429 ||
        (error.status ?: 0) >= 500 -> TRY_AGAIN
    error.problem == AuthProblem.STORAGE -> LOCAL_FILE_ERROR
    error.status in listOf(400, 409, 412, 413, 415, 422, 428) -> INVALID_COMMAND
    else -> PROTOCOL_ERROR
}

