package ua.edu.nure.pasture

import com.sun.net.httpserver.HttpServer
import java.net.HttpURLConnection
import java.net.InetSocketAddress
import java.net.URL
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.AuthRepository
import ua.edu.nure.pasture.storage.*

class AuthTest {
    private val origin = "http://10.0.2.2:8003"
    private lateinit var server: HttpServer
    private lateinit var repo: AuthRepository
    private val store = MemoryStore()
    private var now = 1000L
    @Volatile private var loginStatus = 200
    @Volatile private var profileStatus = 200
    @Volatile private var tokenJson = """{"access_token":"test.token","token_type":"bearer","expires_in":900}"""
    @Volatile private var form = ""
    @Volatile private var method = ""
    @Volatile private var contentType = ""
    @Volatile private var bearer: String? = null
    @Volatile private var redirected = false

    @Before fun start() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/v1/auth/token") { request ->
            method = request.requestMethod
            contentType = request.requestHeaders.getFirst("Content-Type").orEmpty()
            form = request.requestBody.bufferedReader().use { it.readText() }
            request.responseHeaders.add("Location", "/redirected")
            val bytes = tokenJson.toByteArray()
            request.sendResponseHeaders(loginStatus, bytes.size.toLong())
            request.responseBody.use { it.write(bytes) }
        }
        server.createContext("/api/v1/users/me") { request ->
            bearer = request.requestHeaders.getFirst("Authorization")
            val bytes = """{"display_name":"Тестовий обліковий запис"}""".toByteArray()
            request.sendResponseHeaders(profileStatus, bytes.size.toLong())
            request.responseBody.use { it.write(bytes) }
        }
        server.createContext("/redirected") { request ->
            redirected = true
            request.sendResponseHeaders(200, -1)
            request.close()
        }
        server.start()
        val api = AuthApi { url -> URL("http://127.0.0.1:${server.address.port}${url.path}").openConnection() as HttpURLConnection }
        repo = AuthRepository(api, store, true) { now }
        runBlocking { repo.saveAddress(origin) }
    }
    @After fun stop() { server.stop(0) }

    @Test fun formLoginAndProfileUseExistingApi() = runBlocking {
        val session = repo.login(origin, " test+tag@example.invalid ", "fixture +&")
        assertEquals("POST", method)
        assertEquals("application/x-www-form-urlencoded", contentType)
        assertEquals("username=test%2Btag%40example.invalid&password=fixture+%2B%26", form)
        assertEquals("Bearer test.token", bearer)
        assertEquals("Тестовий обліковий запис", session.profile.displayName)
        assertEquals(900_000L, session.remainingMillis)
        assertNotNull(store.session)
    }

    @Test fun rejectedCredentialsAreNotStored() = runBlocking {
        loginStatus = 401
        expect(AuthProblem.CREDENTIALS) { repo.login(origin, "fixture", "fixture") }
        assertNull(store.session)
    }

    @Test fun revokedSessionIsDiscarded() = runBlocking {
        repo.login(origin, "fixture", "fixture")
        profileStatus = 401
        expect(AuthProblem.UNAUTHORIZED) { repo.restore(origin) }
        assertNull(store.session)
    }

    @Test fun aNewRepositoryRestoresValidSessionThroughProfile() = runBlocking {
        repo.login(origin, "fixture", "fixture")
        bearer = null
        now += 1000
        val reopened = AuthRepository(AuthApi { url ->
            URL("http://127.0.0.1:${server.address.port}${url.path}").openConnection() as HttpURLConnection
        }, store, true) { now }
        assertEquals(899_000L, reopened.restore(origin)?.remainingMillis)
        assertEquals("Bearer test.token", bearer)
    }

    @Test fun expiryLogoutAndServerChangeClearTheSession() = runBlocking {
        repo.login(origin, "fixture", "fixture")
        now += 900_000L
        assertNull(repo.restore(origin))
        assertNull(store.session)
        repo.login(origin, "fixture", "fixture")
        repo.logout()
        assertNull(store.session)
        repo.login(origin, "fixture", "fixture")
        repo.saveAddress("https://example.invalid")
        assertNull(store.session)
    }

    @Test fun malformedTokenAndRedirectAreRejected() = runBlocking {
        tokenJson = """{"access_token":"test.token","token_type":"bearer","expires_in":"900"}"""
        expect(AuthProblem.RESPONSE) { repo.login(origin, "fixture", "fixture") }
        loginStatus = 307
        expect(AuthProblem.SERVER) { repo.login(origin, "fixture", "fixture") }
        assertFalse(redirected)
        assertNull(store.session)
    }

    @Test fun addressPolicyRestrictsCleartextAndUserInfo() = runBlocking {
        assertEquals("https://example.invalid", ServerAddress.parse(" HTTPS://Example.Invalid:443/ ", false).origin)
        expect(AuthProblem.ADDRESS) { ServerAddress.parse(origin, false) }
        for (raw in listOf("http://example.invalid", "http://10.0.2.2.evil.invalid", "https://u:p@example.invalid",
            "https://example.invalid:0", "https://example.invalid/api/v1", "https://example.invalid?x=1")) {
            expect(AuthProblem.ADDRESS) { ServerAddress.parse(raw, true) }
        }
    }

    private suspend fun expect(problem: AuthProblem, block: suspend () -> Unit) {
        try { block(); fail("Expected $problem") }
        catch (error: AuthException) { assertEquals(problem, error.problem) }
    }

    private class MemoryStore : SessionStore {
        private var origin = ""
        var session: SavedSession? = null
        override fun address() = origin
        override fun changeAddress(origin: String) { this.origin = origin; clear() }
        override fun read(origin: String) = session.takeIf { origin == this.origin }
        override fun write(origin: String, session: SavedSession) { check(origin == this.origin); this.session = session }
        override fun clear() { session = null }
    }
}
