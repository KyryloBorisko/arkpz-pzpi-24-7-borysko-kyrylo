package ua.edu.nure.pasture.sync

import org.json.JSONArray
import org.json.JSONObject
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.decoding
import ua.edu.nure.pasture.storage.*

internal fun relayBody(station: String, rows: List<RelayEntry>): JSONObject =
    JSONObject().put("station_id", station).put("recovery_mode", false)
        .put("items", JSONArray(rows.map { JSONObject(requireNotNull(it.payload)) }))

internal fun relayAcknowledged(ids: Set<String>, receipt: JSONObject): Set<String> {
    val items = receipt.getJSONArray("items").rows()
    val confirmed = LinkedHashSet<String>()
    var accepted = 0
    var duplicate = 0
    require(items.isNotEmpty())
    for (item in items) {
        val id = item.get("id") as? String ?: throw IllegalArgumentException("receipt.id")
        require(id in ids && confirmed.add(id))
        when (item.get("status")) {
            "accepted" -> accepted++
            "duplicate" -> duplicate++
            else -> throw IllegalArgumentException("receipt.status")
        }
    }
    require(receipt.get("accepted") == accepted && receipt.get("duplicates") == duplicate)
    require(receipt.has("ingest_revision"))
    if (accepted == 0) require(receipt.isNull("ingest_revision"))
    else require(revision(receipt.get("ingest_revision") as? String ?: throw IllegalArgumentException("revision")) > 0)
    return confirmed
}

internal class RelayUpload(
    private val local: OfflineSession,
    private val authorized: suspend () -> Unit,
    private val post: suspend (String, JSONObject) -> JSONObject,
) {
    suspend fun send(farm: String): Boolean {
        var retry = false
        val remaining = local.dao.relayPending(local.scope, farm)
        for ((station, records) in remaining.groupBy { it.station }) {
            for (batch in records.chunked(20)) {
                retry = sendBatch(farm, station, batch) || retry
            }
        }
        return retry
    }

    private suspend fun sendBatch(farm: String, station: String, batch: List<RelayEntry>): Boolean {
        authorized()
        val ids = batch.map { it.id }.toSet()
        val acknowledged = try {
            decoding { relayAcknowledged(ids, post(farm, relayBody(station, batch))) }
        } catch (error: AuthException) {
            if (error.problem == AuthProblem.UNAUTHORIZED) throw error
            // A24 відхиляє некоректний пакет атомарно. Лише явне відхилення дозволяє звузити його.
            if (batch.size > 1 && error.status in listOf(409, 413, 422)) {
                val middle = batch.size / 2
                val left = sendBatch(farm, station, batch.take(middle))
                val right = sendBatch(farm, station, batch.drop(middle))
                return left || right
            }
            val code = failure(error)
            for (row in batch) local.dao.markRelay(row.scope, row.farm, row.id, code)
            return code == TRY_AGAIN
        }
        RelayQueue(local).acknowledge(batch.filter { it.id in acknowledged })
        for (row in batch.filterNot { it.id in acknowledged }) local.dao.markRelay(row.scope, row.farm, row.id, TRY_AGAIN)
        return ids != acknowledged
    }
}

