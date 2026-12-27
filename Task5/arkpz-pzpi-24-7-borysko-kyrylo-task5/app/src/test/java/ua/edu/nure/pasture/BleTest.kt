package ua.edu.nure.pasture

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import ua.edu.nure.pasture.ble.*
import ua.edu.nure.pasture.sync.relayAcknowledged

class BleTest {
    private val vectors = JSONArray(requireNotNull(javaClass.getResource("/task4-ble-frames.json")).readText())

    @Test fun task4FramesPreserveSignedItemsAtAllNegotiatedMtus() = runBlocking {
        for (i in 0 until vectors.length()) {
            val transport = VectorTransport(vectors.getJSONObject(i), busy = i == 1)
            val saved = mutableListOf<SignedMeasurement>()
            BleReader(transport).transfer(vectorFarm, setOf(vectorStation), {
                assertEquals(vectorStation, it.station)
                assertEquals(2, it.ready)
                assertEquals(1, it.pending)
            }) { station, rows -> assertEquals(vectorStation, station); saved += rows }
            assertEquals(2, saved.size)
            saved.forEachIndexed { index, row ->
                val json = JSONObject(row.json)
                assertEquals("aaaaaaaa-aaaa-4aaa-8aaa-00000000000${index + 1}", row.id)
                assertEquals("aaaaaaaa-aaaa-4aaa-8aaa-000000000102", json.getString("deployment_id"))
                assertEquals("aaaaaaaa-aaaa-4aaa-8aaa-000000000200", json.getString("boot_id"))
                assertEquals((index + 1).toString(), json.getString("sample_seq"))
                assertEquals("-2.125", json.getString("value"))
                assertEquals("2026-12-15T09:00:00.123000Z", json.getString("measured_at"))
                assertEquals(signatures[index], json.getString("signature"))
            }
            assertTrue(transport.opcodes.all { it in 1..3 })
        }
    }

    @Test fun missingFragmentAndWrongFarmDoNotPersistPage() = runBlocking {
        val fixture = vectors.getJSONObject(0)
        try {
            BleReader(VectorTransport(fixture, dropOffset = true)).transfer(vectorFarm, setOf(vectorStation), {}) { _, _ -> fail() }
            fail("Corrupted fragment was accepted")
        } catch (error: BleException) { assertEquals(BleProblem.Protocol, error.problem) }
        val transport = VectorTransport(fixture)
        try {
            BleReader(transport).transfer(vectorFarm, emptySet(), {}) { _, _ -> fail() }
            fail("Unknown station was accepted")
        } catch (error: BleException) { assertEquals(BleProblem.WrongStation, error.problem) }
        assertTrue(transport.opcodes.isEmpty())
        try {
            BleReader(VectorTransport(fixture)).transfer(vectorStation, setOf(vectorStation), {}) { _, _ -> fail() }
            fail("Foreign farm was accepted")
        } catch (error: BleException) { assertEquals(BleProblem.WrongStation, error.problem) }
    }

    @Test fun frameHeaderAndCommandsUseUnsignedLittleEndian() {
        assertArrayEquals(unhex("02fffffffffeff06"), control(2, 0xffffffff, 65534, 6))
        val raw = unhex("0100ffffffff0000010001007b")
        assertEquals(0xffffffffL, frame(raw, 23)?.snapshot)
        assertThrows(BleException::class.java) { frame(raw.copyOf(12), 23) }
        assertThrows(BleException::class.java) { frame(raw.copyOf(21), 23) }
        assertNull(frame(unhex("010800000000000000000000"), 23))
    }

    @Test fun a24OnlyAcknowledgesValidSubsetAndRejectsForeignOrRepeatedIds() {
        val first = JSONObject().put("id", "one").put("status", "accepted")
        val duplicate = JSONObject().put("id", "two").put("status", "duplicate")
        val body = JSONObject().put("accepted", 1).put("duplicates", 0).put("ingest_revision", "3")
            .put("items", JSONArray(listOf(first)))
        assertEquals(setOf("one"), relayAcknowledged(setOf("one", "two"), body))
        body.put("duplicates", 1).put("items", JSONArray(listOf(first, duplicate)))
        assertEquals(setOf("one", "two"), relayAcknowledged(setOf("one", "two"), body))
        assertThrows(IllegalArgumentException::class.java) { relayAcknowledged(setOf("one", "other"), body) }
        body.put("items", JSONArray(listOf(first, first)))
        assertThrows(IllegalArgumentException::class.java) { relayAcknowledged(setOf("one", "two"), body) }
        body.put("items", JSONArray(listOf(duplicate))).put("accepted", 0).put("ingest_revision", JSONObject.NULL)
        assertEquals(setOf("two"), relayAcknowledged(setOf("two"), body))
    }

    private val signatures = listOf(
        "ZuLnEtjIiZit4cC1jQ7U7L4DRlpY6SFQvRC9za43cLd9jj1PeCuIBSTFQENROMiySKwMfqg0/R1p4YDpIFMrAQ==",
        "eMRNoHyjW1KFdFJNopovMBwctjc1Er7OsJf1LPrJKPNESnLY0WXccx/YGMwd3NRYEyOgGbhA3ugT5dN7/h+ABQ==",
    )
}

