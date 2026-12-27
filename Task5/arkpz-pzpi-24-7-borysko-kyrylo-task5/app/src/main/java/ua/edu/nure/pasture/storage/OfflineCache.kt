package ua.edu.nure.pasture.storage

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.network.AuthProblem

internal fun networkAvailable(context: Context): Boolean {
    val manager = context.getSystemService(ConnectivityManager::class.java)
    return manager.getNetworkCapabilities(manager.activeNetwork)?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
}

internal class OfflineCache(private val local: OfflineSession) {
    val used = MutableStateFlow(false)

    suspend fun save(route: String, json: JSONObject) = local.dao.snapshot(Snapshot(local.scope, route, json.toString()))

    suspend fun read(route: String): JSONObject? {
        val value = local.dao.snapshot(local.scope, route)?.let(::JSONObject)
        val segments = route.split('/')
        if (segments.size < 3) return value
        val farm = segments[1]
        val memberships = local.dao.snapshot(local.scope, "farms")?.let(::JSONObject)?.optJSONArray("items")
        if (memberships != null && memberships.rows().none { it.getString("id") == farm }) {
            throw AuthException(AuthProblem.FORBIDDEN, 403)
        }
        val kind = when (segments[2]) {
            "pastures" -> "pasture"
            "water-points" -> "water_point"
            "stations" -> "station"
            "inspections" -> "inspection"
            "issues" -> "issue"
            else -> return value
        }
        if (segments.size == 3) {
            val known = local.dao.objects(local.scope, farm, kind)
            if (known.isEmpty()) {
                val checkpoint = local.dao.checkpoint(local.scope, farm)
                return value ?: if (checkpoint != null && (checkpoint.objects > 0 || checkpoint.lastSuccess != null))
                    JSONObject().put("items", JSONArray()) else null
            }
            val saved = value?.optJSONArray("items").rows().associateBy { it.getString("id") }.toMutableMap()
            for (change in known) {
                if (change.version < (saved[change.id]?.optInt("version") ?: 0)) continue
                if (change.deleted) saved.remove(change.id) else {
                    val row = JSONObject(change.json)
                    if (kind == "station" && saved[change.id]?.has("current_deployment_id") == true) {
                        row.put("current_deployment_id", saved[change.id]?.get("current_deployment_id"))
                    }
                    saved[change.id] = row
                }
            }
            if (kind == "station") {
                val deployments = local.dao.objects(local.scope, farm, "station_deployment")
                val byStation = deployments.filterNot { it.deleted }.map { JSONObject(it.json) }
                    .groupBy { it.getString("station_id") }
                for ((id, rows) in byStation) saved[id]?.put("current_deployment_id",
                    rows.firstOrNull { it.isNull("ends_at") }?.getString("id") ?: JSONObject.NULL)
            }
            val sorted = when (kind) {
                "inspection" -> saved.values.sortedByDescending { it.getString("occurred_at") }
                "issue" -> saved.values.sortedByDescending { it.getString("opened_at") }
                else -> saved.values.sortedBy { it.getString("name") }
            }
            return JSONObject().put("items", JSONArray(sorted))
        }
        if (segments.size == 4) {
            val id = segments[3]
            val original = value ?: read(segments.take(3).joinToString("/"))?.optJSONArray("items").rows()
                .find { it.getString("id") == id }
            val change = local.dao.objectRow(local.scope, farm, kind, id)
            if (change == null || change.version < (original?.optInt("version") ?: 0)) return original
            if (change.deleted) throw AuthException(AuthProblem.SERVER, 404)
            val row = JSONObject(change.json)
            if (kind == "station") return read(segments.take(3).joinToString("/"))?.optJSONArray("items").rows()
                .find { it.getString("id") == id } ?: row
            return row
        }
        if (kind == "issue" && segments.size == 5 && segments[4] == "events") {
            val events = local.dao.objects(local.scope, farm, "issue_event").filterNot { it.deleted }
                .map { JSONObject(it.json) }.filter { it.getString("issue_id") == segments[3] }
            val combined = (value?.optJSONArray("items").rows() + events).distinctBy { it.getString("id") }
                .sortedBy { it.getString("created_at") }
            return JSONObject().put("items", JSONArray(combined))
        }
        return value
    }
}

internal fun JSONArray?.rows(): List<JSONObject> = if (this == null) emptyList() else List(length(), ::getJSONObject)

internal fun measurement(scope: String, farm: String, row: JSONObject): CachedMeasurement {
    require(row.getString("farm_id") == farm)
    return CachedMeasurement(scope, farm, UUID.fromString(row.getString("id")).toString(),
        UUID.fromString(row.getString("station_id")).toString(), row.getString("metric_code"),
        Instant.parse(row.getString("measured_at")).toEpochMilli(), row.toString())
}

