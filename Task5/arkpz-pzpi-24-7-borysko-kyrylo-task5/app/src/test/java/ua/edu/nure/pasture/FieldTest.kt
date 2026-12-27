package ua.edu.nure.pasture

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.time.Instant
import java.time.ZoneId
import java.util.Base64
import java.util.UUID
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.*
import ua.edu.nure.pasture.ui.FieldBrowser
import ua.edu.nure.pasture.ui.FieldPage
import ua.edu.nure.pasture.ui.imageMime

class FieldTest {
    private val farm = Farm(UUID.randomUUID(), "Поле", ZoneId.of("Europe/Kyiv"), "worker")
    private val pasture = FieldTarget(UUID.randomUUID(), "Пасовище", TargetKind.Pasture)
    private val water = FieldTarget(UUID.randomUUID(), "Водопій", TargetKind.Water, pasture.id)
    private val now = Instant.parse("2026-12-20T10:00:00Z")
    private val inspectionId = UUID.randomUUID()
    private val photoId = UUID.randomUUID()
    private val png = Base64.getDecoder().decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/0dX+X8AAAAASUVORK5CYII="
    )

    @Test fun inspectionAndIssueUseDifferentTargetContractsAndKeepIds() {
        val gps = Coordinates.from(49.1234567, 36.005)
        val draft = InspectionDraft(inspectionId, water, now, InspectionResult.Attention, "Огляд", gps, null)
        val first = draft.payload()
        assertEquals(pasture.id.toString(), first.getString("pasture_id"))
        assertEquals(water.id.toString(), first.getString("water_point_id"))
        assertEquals("49.123457", first.getString("latitude"))
        assertEquals("36.005000", first.getString("longitude"))
        assertEquals(first.toString(), draft.payload().toString())
        assertTrue(draft.copy(coordinates = null).payload().isNull("latitude"))
        val issue = IssueDraft(UUID.randomUUID(), water, now, "Поломка", null, inspectionId).payload()
        assertEquals(water.id.toString(), issue.getString("water_point_id"))
        assertFalse(issue.has("pasture_id"))
        assertFalse(issue.has("status"))
        assertEquals(inspectionId.toString(), issue.getString("inspection_id"))
    }

    @Test fun localTimeUsesFarmZoneAndRejectsAmbiguityAndFuture() {
        assertEquals(now, fieldTime("20.12.2026 12:00", farm.zone, now))
        assertNull(fieldTime("20.12.2026 12:06", farm.zone, now))
        assertNotNull(fieldTime("20.12.2026 12:05", farm.zone, now))
        assertNull(fieldTime("31.02.2026 10:00", farm.zone, now))
        assertNull(fieldTime("29.03.2026 03:30", farm.zone, now))
        assertNull(fieldTime("25.10.2026 03:30", farm.zone, now))
    }

    @Test fun photoFormatRejectsOtherFormatsTruncatedPngAndApng() {
        assertEquals("image/png", imageMime(png.inputStream()))
        assertNull(imageMime(png.copyOf(png.size - 2).inputStream()))
        assertNull(imageMime("GIF89a".byteInputStream()))
        val animated = ByteArrayOutputStream()
        DataOutputStream(animated).use {
            it.write(png, 0, 33)
            it.writeInt(8)
            it.writeInt(0x6163544c)
            it.writeLong(0)
            it.writeInt(0)
            it.write(png, 33, png.size - 33)
        }
        assertNull(imageMime(animated.toByteArray().inputStream()))
    }

    @Test fun pendingPhotoRetryKeepsIdsBytesAndDoesNotCreateInspectionTwice() = runBlocking {
        val file = kotlin.io.path.createTempFile().toFile().apply { writeBytes(png) }
        try {
            val photo = LocalPhoto(photoId, file, "image/png", png.size, sha256(png), null)
            var creates = 0
            var metadata = 0
            var uploads = 0
            val repo = repository { call ->
                when {
                    call.path.endsWith("/pastures") -> ok(page(asset(pasture)))
                    call.path.endsWith("/water-points") -> ok(page(asset(water).put("pasture_id", pasture.id.toString())))
                    call.path.endsWith("/stations") -> ok(page())
                    call.path.endsWith("/inspections") && call.requestMethod == "GET" -> ok(page())
                    call.path.endsWith("/inspections") && call.requestMethod == "POST" -> {
                        creates++
                        assertEquals(inspectionId.toString(), call.json().getString("id"))
                        201 to inspection()
                    }
                    call.path.endsWith("/inspections/$inspectionId/photos") && call.requestMethod == "POST" -> {
                        metadata++
                        assertEquals(photoId.toString(), call.json().getString("id"))
                        assertEquals(photo.digest, call.json().getString("sha256"))
                        (if (metadata == 1) 201 else 200) to photoRow("pending")
                    }
                    call.path.endsWith("/photos/$photoId/content") -> {
                        uploads++
                        assertEquals("PUT", call.requestMethod)
                        assertEquals("image/png", call.headers["Content-Type"])
                        assertArrayEquals(png, call.output.toByteArray())
                        if (uploads == 1) 503 to JSONObject() else ok(photoRow("ready"))
                    }
                    call.path.endsWith("/inspections/$inspectionId") -> ok(inspection())
                    call.path.endsWith("/inspections/$inspectionId/photos") -> ok(page(photoRow("ready")))
                    else -> error(call.path)
                }
            }
            val browser = FieldBrowser(this) { error("Unexpected 401") }
            browser.open(repo)
            browser.show(farm, FieldPage.Inspections)
            withTimeout(5000) { browser.state.first { !it.busy && it.targets.isNotEmpty() } }
            browser.submit(InspectionDraft(inspectionId, water, now, InspectionResult.Attention, null, null, photo))
            val partial = withTimeout(5000) { browser.state.first { !it.busy && it.error?.status == 503 } }
            assertTrue(partial.inspectionSaved)
            assertTrue(file.exists())
            browser.retryInspection()
            withTimeout(5000) { browser.state.first { !it.busy && it.inspection?.record?.id == inspectionId } }
            assertNull(browser.state.value.pendingInspection)
            assertEquals(1, creates)
            assertEquals(2, metadata)
            assertEquals(2, uploads)
            assertFalse(file.exists())
        } finally { file.delete() }
    }

    @Test fun statusPatchUsesIfMatchAndSurfacesConflictWithoutRetry() = runBlocking {
        val id = UUID.randomUUID()
        val issue = IssueRecord(id, water.id, water.kind, "Поломка", null, IssueStatus.Open, now, 3)
        var calls = 0
        val repo = repository { call ->
            calls++
            assertEquals("/api/v1/farms/${farm.id}/issues/$id", call.path)
            assertEquals("Bearer test", call.headers["Authorization"])
            assertEquals("PATCH", call.requestMethod)
            assertEquals("\"3\"", call.headers["If-Match"])
            assertEquals("in_progress", call.json().getString("status"))
            assertEquals("Перевіряємо", call.json().getString("note"))
            412 to JSONObject()
        }
        try {
            repo.changeStatus(farm, issue, IssueStatus.InProgress, " Перевіряємо ")
            fail("Expected conflict")
        } catch (error: AuthException) { assertEquals(412, error.status) }
        assertEquals(1, calls)
        assertEquals(listOf(IssueStatus.Open), IssueStatus.Resolved.transitions())
    }

    @Test fun rejectsInspectionFromAnotherFarm() = runBlocking {
        val repo = repository { ok(inspection().put("farm_id", UUID.randomUUID().toString())) }
        try { repo.inspection(farm, inspectionId); fail("Accepted another farm") }
        catch (error: AuthException) { assertEquals(AuthProblem.RESPONSE, error.problem) }
    }

    private fun asset(target: FieldTarget) = JSONObject().put("id", target.id.toString())
        .put("farm_id", farm.id.toString()).put("name", target.name)

    private fun inspection() = JSONObject().put("id", inspectionId.toString()).put("farm_id", farm.id.toString())
        .put("pasture_id", pasture.id.toString()).put("water_point_id", water.id.toString())
        .put("occurred_at", now.toString()).put("result", "attention").put("version", 1)

    private fun photoRow(state: String) = JSONObject().put("id", photoId.toString()).put("farm_id", farm.id.toString())
        .put("inspection_id", inspectionId.toString()).put("upload_state", state).put("mime_type", "image/png")
        .put("size_bytes", png.size).put("sha256", sha256(png))

    private fun page(vararg items: JSONObject) = JSONObject().put("items", JSONArray(items.toList()))
        .put("next_cursor", JSONObject.NULL)
    private fun ok(body: JSONObject) = 200 to body
    private fun repository(reply: (Call) -> Pair<Int, JSONObject>) =
        FarmRepository(AuthApi { Call(it, reply) }, ServerAddress.parse("https://example.invalid", false), "test").field

    private class Call(url: URL, private val reply: (Call) -> Pair<Int, JSONObject>) : HttpURLConnection(url) {
        val path = url.path
        val headers = mutableMapOf<String, String>()
        val output = ByteArrayOutputStream()
        private val response by lazy { reply(this) }
        fun json() = JSONObject(output.toString("UTF-8"))
        override fun setRequestMethod(method: String) { this.method = method }
        override fun setRequestProperty(key: String, value: String) { headers[key] = value }
        override fun getOutputStream() = output
        override fun getResponseCode() = response.first
        override fun getInputStream() = ByteArrayInputStream(response.second.toString().toByteArray())
        override fun disconnect() = Unit
        override fun usingProxy() = false
        override fun connect() = Unit
    }
}

