package ua.edu.nure.pasture

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject
import ua.edu.nure.pasture.ble.BleTransport
import ua.edu.nure.pasture.ble.control

internal val vectorFarm = UUID.fromString("aaaaaaaa-aaaa-4aaa-8aaa-000000000100")
internal val vectorStation = UUID.fromString("aaaaaaaa-aaaa-4aaa-8aaa-000000000101")

internal class VectorTransport(vector: JSONObject, private val dropOffset: Boolean = false,
                               private val busy: Boolean = false) : BleTransport {
    override val mtu = vector.getInt("mtu")
    private val info = unhex(vector.getString("information"))
    private val manifest = vector.getJSONArray("manifest").frames()
    private val page = vector.getJSONArray("page").frames()
    val opcodes = mutableListOf<Int>()
    private var document = manifest
    private var offset = 0
    private var sentBusy = false

    override suspend fun information() = info.copyOf()

    override suspend fun command(bytes: ByteArray) {
        val opcode = bytes[0].toInt()
        opcodes += opcode
        when (opcode) {
            1 -> { check(bytes.contentEquals(byteArrayOf(1))); document = manifest; offset = 0 }
            2 -> { check(bytes.contentEquals(control(2, 124, 0, 2))); document = page; offset = 0 }
            3 -> {
                offset = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).getShort(5).toInt() and 65535
                check(bytes.contentEquals(control(3, 124, offset)))
            }
            else -> error("Unexpected opcode")
        }
        sentBusy = false
    }

    override suspend fun data(): ByteArray {
        if (busy && !sentBusy) {
            sentBusy = true
            return ByteArray(12).apply { this[0] = 1; this[1] = 8 }
        }
        val index = document.indexOfFirst { (ByteBuffer.wrap(it).order(ByteOrder.LITTLE_ENDIAN).getShort(6).toInt() and 65535) == offset }
        check(index >= 0)
        return document[if (dropOffset && document === page && index == 1) 0 else index].copyOf()
    }
}

private fun JSONArray.frames() = List(length()) { unhex(getString(it)) }
internal fun unhex(text: String) = text.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

