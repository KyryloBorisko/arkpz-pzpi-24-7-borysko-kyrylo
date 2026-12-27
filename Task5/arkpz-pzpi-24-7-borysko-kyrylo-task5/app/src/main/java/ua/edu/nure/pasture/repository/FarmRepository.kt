package ua.edu.nure.pasture.repository

import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.temporal.ChronoUnit
import java.util.UUID
import java.math.BigDecimal
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.storage.*

data class Farm(val id: UUID, val name: String, val zone: ZoneId, val role: String)
data class Asset(val name: String, val code: String)
data class Station(val id: UUID, val name: String, val code: String, val active: Boolean, val deployed: Boolean)
enum class Metric(val code: String, val unit: String) {
    Air("air_temperature_c", "°C"), Soil("soil_moisture_pct", "%"), Water("water_level_pct", "%")
}
data class Reading(val metric: Metric, val value: BigDecimal, val time: Instant, val quality: String, val timeQuality: String)
enum class Freshness { Missing, Stale, Recent, Unreliable }
fun freshness(reading: Reading?, now: Instant, minutes: Int): Freshness = when {
    reading == null -> Freshness.Missing
    reading.quality != "valid" || reading.timeQuality != "synced" || reading.time > now -> Freshness.Unreliable
    reading.time < now.minusSeconds(minutes * 60L) -> Freshness.Stale
    else -> Freshness.Recent
}

data class StationLatest(val station: Station, val readings: List<Reading>)
data class Overview(val pastures: List<Asset>, val water: List<Asset>, val stations: List<StationLatest>, val freshMinutes: Int)
data class StationHistory(val station: Station, val readings: List<Reading>, val from: Instant, val to: Instant)
data class PlanSummary(val id: UUID, val asOf: Instant, val created: Instant)
data class Reason(val code: String, val metric: Metric?, val candidate: Int?, val bonus: Int?)
data class PlanItem(val rank: Int, val name: String?, val type: String, val priority: String, val score: Int,
                    val base: Int, val trend: Int, val issues: Int, val reasons: List<Reason>, val actions: List<String>)
data class Plan(val summary: PlanSummary, val items: List<PlanItem>)

class FarmRepository internal constructor(private val api: AuthApi, private val server: ServerAddress, private val bearer: String,
                                          internal val local: OfflineSession? = null) {
    internal val cache = local?.let(::OfflineCache)
    internal val field = FieldRepository(this, api, server, bearer)

    internal suspend fun remote(route: String, query: Map<String, String> = emptyMap()): JSONObject {
        if (local?.let { it.expired || !it.connected } == true) throw AuthException(AuthProblem.NETWORK)
        return api.get(server, route, bearer, query)
    }

    internal suspend fun commands(farm: String, body: JSONObject): JSONObject =
        api.write(server, "farms/$farm/sync/operations", bearer, "POST",
            body.toString().toByteArray(Charsets.UTF_8), "application/json", maxBytes = 2 * 1024 * 1024)

    internal suspend fun relay(farm: String, body: JSONObject): JSONObject =
        api.write(server, "farms/$farm/measurements:batch", bearer, "POST",
            body.toString().toByteArray(Charsets.UTF_8), "application/json")

    internal suspend fun get(route: String): JSONObject = try {
        remote(route).also { cache?.save(route, it) }
    } catch (error: AuthException) {
        if (error.problem != AuthProblem.NETWORK) throw error
        cache?.used?.value = true
        cache?.read(route) ?: throw error
    }

    internal suspend fun <T> pages(route: String, limit: Int = 100, query: Map<String, String> = emptyMap(),
                                  decode: (JSONObject) -> T): List<T> {
        val rows = try {
            fetchPages(route, limit, query).also {
                if (query.isEmpty()) cache?.save(route, JSONObject().put("items", JSONArray(it)))
            }
        } catch (error: AuthException) {
            if (error.problem != AuthProblem.NETWORK || query.isNotEmpty()) throw error
            cache?.used?.value = true
            (cache?.read(route) ?: throw error).getJSONArray("items").rows()
        }
        return rows.map(decode)
    }

    internal suspend fun fetchPages(route: String, limit: Int, query: Map<String, String> = emptyMap()): List<JSONObject> {
        val seen = mutableSetOf<String>()
        val rows = mutableListOf<JSONObject>()
        var cursor: String? = null
        repeat(100) {
            val arguments = mapOf("limit" to limit.toString()) + (cursor?.let { mapOf("cursor" to it) } ?: query)
            val page = remote(route, arguments)
            rows += page.getJSONArray("items").rows()
            if (page.isNull("next_cursor")) return rows
            cursor = page.getString("next_cursor")
            if (cursor.isNullOrBlank() || !seen.add(cursor!!)) throw AuthException(AuthProblem.RESPONSE)
        }
        throw AuthException(AuthProblem.RESPONSE)
    }

    suspend fun farms(): List<Farm> = decoding {
        pages("farms") { Farm(it.uuid(), it.getString("name"), ZoneId.of(it.getString("timezone")), it.getString("role")) }
    }

    suspend fun stations(farm: Farm): List<Station> = decoding {
        pages("farms/${farm.id}/stations") { it.station(farm) }
    }

    suspend fun overview(farm: Farm): Overview = decoding {
        coroutineScope {
            val root = "farms/${farm.id}"
            val pastures = async { pages("$root/pastures") { it.asset(farm) } }
            val water = async { pages("$root/water-points") { it.asset(farm) } }
            val limit = async {
                val dto = get("$root/analytics/settings")
                dto.getJSONObject("parameters").getInt("max_age_minutes").also { require(it > 0) }
            }
            val latest = stations(farm).chunked(6).flatMap { group ->
                group.map { station -> async {
                    val route = "$root/stations/${station.id}/latest-measurements"
                    val rows = try { get(route).getJSONArray("items").rows() }
                    catch (error: AuthException) {
                        val db = local ?: throw error
                        if (error.problem != AuthProblem.NETWORK) throw error
                        Metric.entries.mapNotNull { metric ->
                            db.dao.measurements(db.scope, farm.id.toString(), station.id.toString(), metric.code, 0,
                                Instant.now().plusSeconds(1).toEpochMilli()).lastOrNull()?.let { JSONObject(it.json) }
                        }
                    }
                    StationLatest(station, rows.mapNotNull { it.reading(farm, station.id) })
                } }.awaitAll()
            }
            Overview(pastures.await(), water.await(), latest, limit.await())
        }
    }

    suspend fun history(farm: Farm, id: UUID, metric: Metric, hours: Long, now: Instant = Instant.now()): StationHistory = decoding {
        require(hours == 24L || hours == 168L)
        val to = now.truncatedTo(ChronoUnit.MICROS)
        val from = to.minus(Duration.ofHours(hours))
        val root = "farms/${farm.id}"
        val station = get("$root/stations/$id").station(farm)
        require(station.id == id)
        val records = try {
            fetchPages("$root/measurements", 500, mapOf("station_id" to id.toString(),
                "metric_code" to metric.code, "from" to from.toString(), "to" to to.toString())).also { rows ->
                local?.let { db -> db.dao.measurements(rows.map { measurement(db.scope, farm.id.toString(), it) }) }
            }
        } catch (error: AuthException) {
            val db = local ?: throw error
            if (error.problem != AuthProblem.NETWORK) throw error
            cache?.used?.value = true
            db.dao.measurements(db.scope, farm.id.toString(), id.toString(), metric.code, from.toEpochMilli(), to.toEpochMilli())
                .map { JSONObject(it.json) }
        }
        val data = records.mapNotNull { it.reading(farm, id) }.filter { it.metric == metric }.sortedBy { it.time }
        StationHistory(station, data, from, to)
    }

    suspend fun plans(farm: Farm): List<PlanSummary> = decoding {
        pages("farms/${farm.id}/inspection-plans") { it.summary(farm) }
    }

    suspend fun plan(farm: Farm, id: UUID): Plan = decoding {
        val dto = get("farms/${farm.id}/inspection-plans/$id")
        val summary = dto.summary(farm)
        require(summary.id == id)
        Plan(summary, dto.getJSONArray("items").objects().map { item ->
            PlanItem(item.getInt("rank"), item.optJSONObject("object_snapshot")?.optString("name")?.takeIf(String::isNotBlank),
                item.getString("object_type"), item.getString("priority"), item.getInt("score"), item.getInt("base_score"),
                item.getInt("trend_bonus"), item.getInt("issue_bonus"),
                item.optJSONArray("reasons")?.objects()?.map {
                    Reason(it.getString("code"), metric(it.optString("metric_code")),
                        it.optInt("candidate_score", -1).takeIf { n -> n >= 0 },
                        it.optInt("score", -1).takeIf { n -> n >= 0 })
                }.orEmpty(),
                item.optJSONArray("recommended_actions")?.let { list -> List(list.length(), list::getString) }.orEmpty())
        }.sortedBy { it.rank })
    }
}

private fun JSONArray.objects() = List(length(), ::getJSONObject)
internal fun JSONObject.uuid(key: String = "id") = UUID.fromString(getString(key))
internal fun JSONObject.requireFarm(farm: Farm) = require(uuid("farm_id") == farm.id)
private fun JSONObject.asset(farm: Farm): Asset {
    requireFarm(farm)
    return Asset(getString("name"), getString("code"))
}
private fun JSONObject.station(farm: Farm): Station {
    requireFarm(farm)
    return Station(uuid(), getString("name"), getString("code"), getBoolean("is_active"), !isNull("current_deployment_id"))
}
private fun metric(code: String) = Metric.entries.firstOrNull { it.code == code }
private fun JSONObject.reading(farm: Farm, station: UUID): Reading? {
    requireFarm(farm)
    require(uuid("station_id") == station)
    return metric(getString("metric_code"))?.let {
        Reading(it, getString("value").toBigDecimal(), Instant.parse(getString("measured_at")),
            getString("quality"), getString("time_quality"))
    }
}
private fun JSONObject.summary(farm: Farm): PlanSummary {
    requireFarm(farm)
    return PlanSummary(uuid(), Instant.parse(getString("as_of")), Instant.parse(getString("created_at")))
}
internal suspend inline fun <T> decoding(block: () -> T): T =
    try { block() }
    catch (_: JSONException) { throw AuthException(AuthProblem.RESPONSE) }
    catch (_: IllegalArgumentException) { throw AuthException(AuthProblem.RESPONSE) }
    catch (_: java.time.DateTimeException) { throw AuthException(AuthProblem.RESPONSE) }
