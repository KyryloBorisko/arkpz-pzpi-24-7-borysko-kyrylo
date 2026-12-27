package ua.edu.nure.pasture.ble

import java.math.BigDecimal
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Base64
import java.util.UUID
import kotlinx.coroutines.delay
import org.json.JSONException
import org.json.JSONObject
import ua.edu.nure.pasture.storage.rows

internal val serviceUuid = UUID.fromString("c8b10000-6d2f-4e89-9bd4-42ac3551a501")
internal val informationUuid = UUID.fromString("c8b10001-6d2f-4e89-9bd4-42ac3551a501")
internal val controlUuid = UUID.fromString("c8b10002-6d2f-4e89-9bd4-42ac3551a501")
internal val dataUuid = UUID.fromString("c8b10003-6d2f-4e89-9bd4-42ac3551a501")
private const val HEADER = 12
private const val PAGE_LIMIT = 6
private const val CAPACITY = 64

internal enum class BleProblem { Unsupported, Disabled, Permission, Location, Scan, Pairing, Connection, Timeout, Access, Changed, Storage, Protocol, WrongStation }
internal class BleException(val problem: BleProblem) : Exception()
internal data class StationInformation(val station: UUID, val ready: Int, val pending: Int, val snapshot: Boolean)
internal data class SignedMeasurement(val id: String, val json: String)
internal data class BleFrame(val snapshot: Long, val offset: Int, val total: Int, val payload: ByteArray)

internal interface BleTransport {
    val mtu: Int
    suspend fun information(): ByteArray
    suspend fun command(bytes: ByteArray)
    suspend fun data(): ByteArray
}

internal fun information(bytes: ByteArray): StationInformation {
    if (bytes.size != 20 || bytes[0] != 1.toByte()) throw BleException(BleProblem.Protocol)
    val flags = bytes[1].unsigned()
    val ready = bytes[2].unsigned()
    val pending = bytes[3].unsigned()
    if (flags !in 0..1 || ready + pending > CAPACITY) throw BleException(BleProblem.Protocol)
    val network = ByteBuffer.wrap(bytes, 4, 16)
    return StationInformation(UUID(network.long, network.long), ready, pending, flags == 1)
}

internal fun frame(bytes: ByteArray, mtu: Int): BleFrame? {
    if (mtu !in 23..517 || bytes.size !in HEADER..minOf(mtu - 3, 200) || bytes[0] != 1.toByte()) {
        throw BleException(BleProblem.Protocol)
    }
    val status = bytes[1].unsigned()
    if (status != 0) {
        if (bytes.size != HEADER || bytes.drop(2).any { it != 0.toByte() }) throw BleException(BleProblem.Protocol)
        return when (status) {
            8 -> null
            1, 7 -> throw BleException(BleProblem.Access)
            3, 4 -> throw BleException(BleProblem.Changed)
            6 -> throw BleException(BleProblem.Storage)
            else -> throw BleException(BleProblem.Protocol)
        }
    }
    val header = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
    val snapshot = header.getInt(2).toLong() and 0xffffffffL
    val offset = header.getShort(6).toInt() and 0xffff
    val total = header.getShort(8).toInt() and 0xffff
    val length = header.getShort(10).toInt() and 0xffff
    if (snapshot == 0L || total !in 1..8192 || offset > total || length > total - offset || bytes.size != HEADER + length) {
        throw BleException(BleProblem.Protocol)
    }
    return BleFrame(snapshot, offset, total, bytes.copyOfRange(HEADER, bytes.size))
}

internal fun control(opcode: Int, snapshot: Long, offset: Int, count: Int = 0): ByteArray {
    require(opcode == 2 || opcode == 3)
    require(snapshot in 1..0xffffffffL && offset in 0..65535 && (opcode != 2 || count in 1..PAGE_LIMIT))
    return ByteBuffer.allocate(if (opcode == 2) 8 else 7).order(ByteOrder.LITTLE_ENDIAN).apply {
        put(opcode.toByte()); putInt(snapshot.toInt()); putShort(offset.toShort())
        if (opcode == 2) put(count.toByte())
    }.array()
}

internal class BleReader(private val link: BleTransport) {
    suspend fun transfer(farm: UUID, stations: Set<UUID>, identify: (StationInformation) -> Unit,
                         persist: suspend (UUID, List<SignedMeasurement>) -> Unit) {
        val device = information(link.information())
        if (device.station !in stations) throw BleException(BleProblem.WrongStation)
        identify(device)
        try {
            snapshot(farm, device.station, persist)
        } catch (error: BleException) {
            if (error.problem != BleProblem.Changed) throw error
            snapshot(farm, device.station, persist)
        }
    }

    private suspend fun snapshot(farm: UUID, station: UUID, persist: suspend (UUID, List<SignedMeasurement>) -> Unit) {
        val (token, manifest) = document(byteArrayOf(1), null)
        parse {
            checkScope(manifest, farm, station, token)
            require(manifest.get("protocol") == "pasture-ble-v1")
            uuid(manifest.string("boot_id"))
        }
        val total = parse {
            val ready = manifest.integer("ready")
            val pending = manifest.integer("pending")
            require(ready in 0..CAPACITY && pending in 0..CAPACITY && ready + pending <= CAPACITY)
            require(manifest.integer("page_limit") == PAGE_LIMIT)
            ready
        }
        var index = 0
        val seen = HashSet<String>()
        while (index < total) {
            val count = minOf(PAGE_LIMIT, total - index)
            val (_, page) = document(control(2, token, index, count), token)
            val items = parse {
                checkScope(page, farm, station, token)
                require(page.integer("page_start") == index)
                val end = index + count
                if (end == total) require(page.has("next_index") && page.isNull("next_index"))
                else require(page.integer("next_index") == end)
                page.getJSONArray("items").rows().map(::measurement).also { rows ->
                    require(rows.size == count && rows.all { seen.add(it.id) })
                }
            }
            persist(station, items)
            index += count
        }
    }

    private suspend fun document(command: ByteArray, expected: Long?): Pair<Long, JSONObject> {
        link.command(command)
        val first = read()
        if (expected != null && first.snapshot != expected) throw BleException(BleProblem.Protocol)
        val output = ByteArray(first.total)
        var offset = 0
        var part = first
        while (true) {
            if (part.snapshot != first.snapshot || part.total != first.total || part.offset != offset ||
                part.payload.isEmpty()) throw BleException(BleProblem.Protocol)
            part.payload.copyInto(output, offset)
            offset += part.payload.size
            if (offset == output.size) break
            link.command(control(3, first.snapshot, offset))
            part = read()
        }
        return first.snapshot to parse { JSONObject(output.decodeToString(throwOnInvalidSequence = true)) }
    }

    private suspend fun read(): BleFrame {
        repeat(30) {
            frame(link.data(), link.mtu)?.let { return it }
            delay(50)
        }
        throw BleException(BleProblem.Timeout)
    }
}

private fun checkScope(row: JSONObject, farm: UUID, station: UUID, token: Long) {
    if (uuid(row.string("farm_id")) != farm || uuid(row.string("station_id")) != station) throw BleException(BleProblem.WrongStation)
    require(row.string("snapshot_id") == token.toString())
}

private fun measurement(row: JSONObject): SignedMeasurement {
    val keys = listOf("id", "deployment_id", "boot_id", "sample_seq", "metric_code", "value",
        "measured_at", "quality", "time_quality", "signature")
    require(row.keys().asSequence().toSet() == keys.toSet())
    for (key in keys.take(3)) uuid(row.string(key))
    val sequence = row.string("sample_seq")
    require(sequence.matches(Regex("0|[1-9][0-9]{0,18}")) && sequence.toLongOrNull() != null)
    val kind = row.string("metric_code")
    require(kind in setOf("air_temperature_c", "soil_moisture_pct", "water_level_pct"))
    val raw = row.string("value")
    require(raw.matches(Regex("-?(0|[1-9][0-9]{0,2})\\.[0-9]{3}")))
    val value = raw.toBigDecimal()
    require(value >= BigDecimal(if (kind == "air_temperature_c") -80 else 0) && value <= BigDecimal(100))
    val utc = row.string("measured_at")
    require(utc.length == 27)
    val time = LocalDateTime.parse(utc, UTC_FORMAT)
    require(time.year in 2020..2037)
    require(row.string("quality") in setOf("valid", "suspect"))
    require(row.string("time_quality") in setOf("synced", "estimated"))
    val signature = row.string("signature")
    require(signature.length == 88)
    val bytes = Base64.getDecoder().decode(signature)
    require(bytes.size == 64 && Base64.getEncoder().encodeToString(bytes) == signature)
    val stable = JSONObject()
    for (key in keys) stable.put(key, row.string(key))
    return SignedMeasurement(row.string("id"), stable.toString())
}

private val UTC_FORMAT = DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ss.SSSSSS'Z'").withResolverStyle(ResolverStyle.STRICT)
private val UUID_FORMAT = Regex("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
private fun uuid(value: String): UUID { require(UUID_FORMAT.matches(value)); return UUID.fromString(value) }
private fun Byte.unsigned() = toInt() and 255
private fun JSONObject.string(key: String) = get(key) as? String ?: throw IllegalArgumentException(key)
private fun JSONObject.integer(key: String) = get(key) as? Int ?: throw IllegalArgumentException(key)
private inline fun <T> parse(block: () -> T): T = try { block() }
    catch (_: JSONException) { throw BleException(BleProblem.Protocol) }
    catch (_: IllegalArgumentException) { throw BleException(BleProblem.Protocol) }
    catch (_: java.time.DateTimeException) { throw BleException(BleProblem.Protocol) }
    catch (_: java.nio.charset.CharacterCodingException) { throw BleException(BleProblem.Protocol) }

