package ua.edu.nure.pasture

import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.network.AuthProblem
import ua.edu.nure.pasture.storage.PendingOperation
import ua.edu.nure.pasture.storage.accountScope
import ua.edu.nure.pasture.sync.*

class SyncTest {
    private val user = UUID.randomUUID()
    private val farm = UUID.randomUUID().toString()
    private val scope = accountScope("https://pasture.example", user)
    private val create = PendingOperation(scope, farm, UUID.randomUUID().toString(), UUID.randomUUID().toString(),
        "inspection", "create", null, """{"result":"ok"}""", 1L)
    private val update = create.copy(operationId = UUID.randomUUID().toString(), kind = "issue", action = "update",
        baseVersion = 2, json = """{"status":"resolved"}""")

    @Test fun originAndVerifiedAccountSeparateStorage() {
        assertNotEquals(scope, accountScope("https://other.example", user))
        assertNotEquals(scope, accountScope("https://pasture.example", UUID.randomUUID()))
        assertEquals(scope, accountScope("https://pasture.example", user))
    }

    @Test fun createAndVersionedUpdateKeepTheirOperationIdentity() {
        assertEquals(create.operationId, operationJson(create).getString("operation_id"))
        assertEquals(create.resourceId, operationJson(create).getString("resource_id"))
        assertFalse(operationJson(create).has("base_version"))
        assertFalse(operationJson(create).getJSONObject("data").has("id"))
        assertEquals(2, operationJson(update).getInt("base_version"))
        assertEquals(operationJson(update).toString(), operationJson(update.copy(error = TRY_AGAIN)).toString())
    }

    @Test fun mixedReceiptsKeepSuccessAndVersionConflictSeparate() {
        val accepted = JSONObject().put("operation_id", create.operationId).put("status", 201).put("replayed", true)
            .put("body", JSONObject().put("id", create.resourceId).put("farm_id", farm).put("version", 1))
        val rejected = JSONObject().put("operation_id", update.operationId).put("status", 409)
            .put("error", JSONObject().put("code", "VERSION_CONFLICT").put("current_version", 4))
        val parsed = receipts(listOf(create, update), JSONObject().put("results", JSONArray(listOf(accepted, rejected))))
        assertEquals(201, parsed[0].status)
        assertEquals(409, parsed[1].status)
        assertEquals(4, parsed[1].currentVersion)
        assertNull(parsed[1].body)
        assertThrows(IllegalArgumentException::class.java) {
            receipts(listOf(update, create), JSONObject().put("results", JSONArray(listOf(accepted, rejected))))
        }
        accepted.getJSONObject("body").put("farm_id", UUID.randomUUID().toString())
        assertThrows(IllegalArgumentException::class.java) {
            receipts(listOf(create, update), JSONObject().put("results", JSONArray(listOf(accepted, rejected))))
        }
    }

    @Test fun revisionsAndRetryClassificationFollowContracts() {
        assertEquals(Long.MAX_VALUE, revision(Long.MAX_VALUE.toString()))
        assertThrows(IllegalArgumentException::class.java) { revision("01") }
        assertThrows(IllegalArgumentException::class.java) { revision("-1") }
        assertEquals(TRY_AGAIN, failure(AuthException(AuthProblem.NETWORK)))
        assertEquals(TRY_AGAIN, failure(AuthException(AuthProblem.SERVER, 410)))
        assertEquals(ACCESS_DENIED, failure(AuthException(AuthProblem.FORBIDDEN, 403)))
        assertEquals(AUTH_REQUIRED, failure(AuthException(AuthProblem.UNAUTHORIZED, 401)))
        assertEquals(INVALID_COMMAND, failure(AuthException(AuthProblem.SERVER, 412)))
    }
}

