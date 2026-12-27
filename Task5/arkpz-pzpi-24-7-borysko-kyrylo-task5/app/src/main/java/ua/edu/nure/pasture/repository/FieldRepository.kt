package ua.edu.nure.pasture.repository

import java.io.File
import java.math.BigDecimal
import java.math.RoundingMode
import java.security.MessageDigest
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.time.temporal.ChronoUnit
import java.util.UUID
import org.json.JSONObject
import ua.edu.nure.pasture.network.*

internal const val PHOTO_LIMIT = 10 * 1024 * 1024
internal const val PHOTO_PIXELS = 20_000_000L

internal enum class TargetKind(val field: String) {
    Pasture("pasture_id"), Water("water_point_id"), Station("station_id")
}
internal data class FieldTarget(val id: UUID, val name: String, val kind: TargetKind, val pastureId: UUID? = null)
internal enum class InspectionResult(val wire: String) { Ok("ok"), Attention("attention"), Unavailable("unavailable") }
internal enum class IssueStatus(val wire: String) {
    Open("open"), InProgress("in_progress"), Resolved("resolved");

    fun transitions() = when (this) {
        Open -> listOf(InProgress, Resolved)
        InProgress -> listOf(Open, Resolved)
        Resolved -> listOf(Open)
    }
}
internal data class Coordinates(val latitude: String, val longitude: String) {
    companion object {
        fun from(latitude: Double, longitude: Double): Coordinates {
            require(latitude in -90.0..90.0 && longitude in -180.0..180.0)
            fun decimal(value: Double) = BigDecimal.valueOf(value).setScale(6, RoundingMode.HALF_UP).toPlainString()
            return Coordinates(decimal(latitude), decimal(longitude))
        }
    }
}

internal val fieldTimeFormat: DateTimeFormatter = DateTimeFormatter.ofPattern("dd.MM.uuuu HH:mm")
    .withResolverStyle(ResolverStyle.STRICT)

internal fun fieldTime(text: String, zone: ZoneId, now: Instant = Instant.now()): Instant? {
    val local = try { LocalDateTime.parse(text.trim(), fieldTimeFormat) } catch (_: java.time.DateTimeException) { return null }
    val offset = zone.rules.getValidOffsets(local).singleOrNull() ?: return null
    return local.toInstant(offset).takeIf { it <= now.plusSeconds(300) }
}

internal fun utcNow(): Instant = Instant.now().truncatedTo(ChronoUnit.MICROS)
internal fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
    .digest(bytes).joinToString("") { "%02x".format(it.toInt() and 0xff) }

internal data class LocalPhoto(val id: UUID, val file: File, val mime: String, val size: Int, val digest: String,
                               val captured: Instant?)
internal data class InspectionDraft(val id: UUID, val target: FieldTarget, val time: Instant, val result: InspectionResult,
                                    val comment: String?, val coordinates: Coordinates?, val photo: LocalPhoto?) {
    fun payload(): JSONObject {
        val parent = when (target.kind) {
            TargetKind.Pasture -> target.id
            TargetKind.Water -> requireNotNull(target.pastureId)
            TargetKind.Station -> error("Inspection target")
        }
        return JSONObject().put("id", id.toString()).put("pasture_id", parent.toString())
            .put("water_point_id", if (target.kind == TargetKind.Water) target.id.toString() else JSONObject.NULL)
            .put("occurred_at", time.toString()).put("result", result.wire).put("comment", comment ?: JSONObject.NULL)
            .put("latitude", coordinates?.latitude ?: JSONObject.NULL).put("longitude", coordinates?.longitude ?: JSONObject.NULL)
    }
}

internal data class IssueDraft(val id: UUID, val target: FieldTarget, val time: Instant, val title: String,
                               val description: String?, val inspectionId: UUID?) {
    fun payload(): JSONObject = JSONObject().put("id", id.toString()).put(target.kind.field, target.id.toString())
        .put("opened_at", time.toString()).put("title", title).put("description", description ?: JSONObject.NULL)
        .put("inspection_id", inspectionId?.toString() ?: JSONObject.NULL)
}

internal data class InspectionRecord(val id: UUID, val pasture: UUID, val water: UUID?, val time: Instant,
    val result: InspectionResult, val comment: String?, val coordinates: Coordinates?, val version: Int)
internal data class PhotoRecord(val id: UUID, val state: String, val mime: String, val size: Int, val digest: String)
internal data class IssueRecord(val id: UUID, val target: UUID, val kind: TargetKind, val title: String,
    val description: String?, val status: IssueStatus, val time: Instant, val version: Int)
internal data class IssueEvent(val id: UUID, val kind: String, val from: IssueStatus?, val to: IssueStatus,
    val time: Instant, val note: String?)
internal data class InspectionDetails(val record: InspectionRecord, val photos: List<PhotoRecord>)
internal data class IssueDetails(val record: IssueRecord, val events: List<IssueEvent>)

internal class FieldRepository(private val farms: FarmRepository, private val api: AuthApi,
                               private val server: ServerAddress, private val bearer: String) {
    val local get() = farms.local
    private fun root(farm: Farm) = "farms/${farm.id}"
    private suspend fun write(route: String, body: JSONObject, method: String = "POST", version: Int? = null) =
        api.write(server, route, bearer, method, body.toString().toByteArray(Charsets.UTF_8), "application/json", version)

    suspend fun targets(farm: Farm): List<FieldTarget> = decoding {
        farms.pages("${root(farm)}/pastures") {
            it.requireFarm(farm)
            FieldTarget(it.uuid(), it.getString("name"), TargetKind.Pasture)
        } + farms.pages("${root(farm)}/water-points") {
            it.requireFarm(farm)
            FieldTarget(it.uuid(), it.getString("name"), TargetKind.Water, it.uuid("pasture_id"))
        } + farms.stations(farm).map { FieldTarget(it.id, it.name, TargetKind.Station) }
    }

    suspend fun inspections(farm: Farm): List<InspectionRecord> = decoding {
        farms.pages("${root(farm)}/inspections") { it.inspection(farm) }
    }

    suspend fun inspection(farm: Farm, id: UUID): InspectionDetails = decoding {
        val route = "${root(farm)}/inspections/$id"
        val record = farms.get(route).inspection(farm).also { require(it.id == id) }
        val photos = try { farms.pages("$route/photos") { it.photoRecord(farm, id) } }
        catch (error: AuthException) {
            if (error.problem != AuthProblem.NETWORK) throw error
            emptyList()
        }
        InspectionDetails(record, photos)
    }

    suspend fun createInspection(farm: Farm, draft: InspectionDraft): InspectionRecord = decoding {
        write("${root(farm)}/inspections", draft.payload()).inspection(farm).also { require(it.id == draft.id) }
    }

    suspend fun upload(farm: Farm, inspection: UUID, photo: LocalPhoto) = decoding {
        val bytes = try {
            photo.file.inputStream().use { input ->
                val data = ByteArray(photo.size)
                java.io.DataInputStream(input).readFully(data)
                if (input.read() != -1) throw java.io.IOException()
                data
            }
        } catch (_: java.io.IOException) { throw AuthException(AuthProblem.STORAGE) }
        if (bytes.size != photo.size || sha256(bytes) != photo.digest) throw AuthException(AuthProblem.STORAGE)
        val meta = JSONObject().put("id", photo.id.toString()).put("mime_type", photo.mime)
            .put("size_bytes", photo.size).put("sha256", photo.digest)
            .put("captured_at", photo.captured?.toString() ?: JSONObject.NULL)
        val row = write("${root(farm)}/inspections/$inspection/photos", meta).photoRecord(farm, inspection)
        fun check(record: PhotoRecord) {
            require(record.id == photo.id && record.digest == photo.digest && record.size == photo.size && record.mime == photo.mime)
        }
        check(row)
        val uploaded = api.write(server, "${root(farm)}/photos/${photo.id}/content", bearer, "PUT", bytes, photo.mime)
            .photoRecord(farm, inspection)
        check(uploaded)
        require(uploaded.state == "ready")
    }

    suspend fun photo(farm: Farm, photo: PhotoRecord): ByteArray {
        if (local?.let { it.expired || !it.connected } == true) throw AuthException(AuthProblem.NETWORK)
        val bytes = api.photo(server, "${root(farm)}/photos/${photo.id}/content", bearer, PHOTO_LIMIT)
        if (bytes.size != photo.size || sha256(bytes) != photo.digest) throw AuthException(AuthProblem.RESPONSE)
        return bytes
    }

    suspend fun issues(farm: Farm): List<IssueRecord> = decoding {
        farms.pages("${root(farm)}/issues") { it.issue(farm) }
    }

    suspend fun issue(farm: Farm, id: UUID): IssueDetails = decoding {
        val route = "${root(farm)}/issues/$id"
        val record = farms.get(route).issue(farm).also { require(it.id == id) }
        IssueDetails(record, farms.pages("$route/events") {
            it.requireFarm(farm)
            require(it.uuid("issue_id") == id)
            IssueEvent(it.uuid(), it.getString("event_kind"), it.optional("old_status")?.let(::status),
                status(it.getString("new_status")), Instant.parse(it.getString("created_at")), it.optional("note"))
        })
    }

    suspend fun createIssue(farm: Farm, draft: IssueDraft): IssueRecord = decoding {
        write("${root(farm)}/issues", draft.payload()).issue(farm).also { require(it.id == draft.id) }
    }

    suspend fun changeStatus(farm: Farm, issue: IssueRecord, next: IssueStatus, note: String?): IssueRecord = decoding {
        require(next in issue.status.transitions() && issue.version > 0)
        val body = JSONObject().put("status", next.wire)
        if (!note.isNullOrBlank()) body.put("note", note.trim())
        write("${root(farm)}/issues/${issue.id}", body, "PATCH", issue.version).issue(farm)
            .also { require(it.id == issue.id && it.status == next && it.version > issue.version) }
    }
}

private fun JSONObject.optional(key: String) = if (isNull(key)) null else getString(key)
private fun JSONObject.optionalId(key: String) = optional(key)?.let(UUID::fromString)
private fun status(wire: String) = requireNotNull(IssueStatus.entries.firstOrNull { it.wire == wire })

private fun JSONObject.inspection(farm: Farm): InspectionRecord {
    requireFarm(farm)
    val lat = optional("latitude")
    val lon = optional("longitude")
    require((lat == null) == (lon == null))
    return InspectionRecord(uuid(), uuid("pasture_id"), optionalId("water_point_id"),
        Instant.parse(getString("occurred_at")), requireNotNull(InspectionResult.entries.firstOrNull { it.wire == getString("result") }),
        optional("comment"), if (lat != null && lon != null) Coordinates(lat, lon) else null, getInt("version"))
}

private fun JSONObject.photoRecord(farm: Farm, inspection: UUID): PhotoRecord {
    requireFarm(farm)
    require(uuid("inspection_id") == inspection)
    return PhotoRecord(uuid(), getString("upload_state"), getString("mime_type"), getInt("size_bytes"), getString("sha256"))
}

private fun JSONObject.issue(farm: Farm): IssueRecord {
    requireFarm(farm)
    val (kind, id) = TargetKind.entries.mapNotNull { kind -> optionalId(kind.field)?.let { kind to it } }.singleOrNull()
        ?: throw IllegalArgumentException("Issue target")
    return IssueRecord(uuid(), id, kind, getString("title"), optional("description"), status(getString("status")),
        Instant.parse(getString("opened_at")), getInt("version"))
}
