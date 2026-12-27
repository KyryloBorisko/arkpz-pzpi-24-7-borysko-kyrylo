package ua.edu.nure.pasture

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.math.BigDecimal
import java.net.HttpURLConnection
import java.net.InetSocketAddress
import java.net.URL
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.*
import ua.edu.nure.pasture.ui.*

class FarmTest {
    private val first = UUID(0, 1)
    private val second = UUID(0, 2)
    private val station = UUID(0, 3)
    private val plan = UUID(0, 4)
    private val time = Instant.parse("2026-12-15T08:15:00Z")
    private lateinit var server: HttpServer
    private val threads = Executors.newCachedThreadPool()
    private val release = CountDownLatch(1)
    @Volatile private var delayFirst = false
    @Volatile private var refuseSecond = 0
    @Volatile private var foreign = false
    private val entered = CountDownLatch(1)

    @Before fun start() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.executor = threads
        server.createContext("/api/v1", ::respond)
        server.start()
    }

    @After fun stop() {
        release.countDown()
        server.stop(0)
        threads.shutdownNow()
    }

    private fun repository() = FarmRepository(
        AuthApi { url -> URL("http://127.0.0.1:${server.address.port}${url.file}").openConnection() as HttpURLConnection },
        ServerAddress.parse("https://example.invalid", false), "test.token",
    )

    private fun respond(exchange: HttpExchange) {
        val route = exchange.requestURI.path.removePrefix("/api/v1/")
        val query = exchange.requestURI.rawQuery.orEmpty()
        val id = if (route.startsWith("farms/$second/")) second else first
        var status = 200
        val body = when {
            exchange.requestHeaders.getFirst("Authorization") != "Bearer test.token" -> { status = 401; "{}" }
            route == "farms" && query == "limit=100" -> """{"items":[${farm(first)}],"next_cursor":"next+&"}"""
            route == "farms" && query == "limit=100&cursor=next%2B%26" -> page(farm(second))
            route == "farms/$first/pastures" && delayFirst -> {
                entered.countDown()
                release.await(5, TimeUnit.SECONDS)
                page(asset(first))
            }
            id == second && refuseSecond != 0 -> { status = refuseSecond; "{}" }
            route.endsWith("/pastures") -> page(asset(id))
            route.endsWith("/water-points") -> page()
            route.endsWith("/analytics/settings") -> """{"version":1,"source":"farm","parameters":{"max_age_minutes":90}}"""
            route.endsWith("/stations") -> page(station(id))
            route.endsWith("/stations/$station") -> station(id)
            route.endsWith("/latest-measurements") -> page(reading(if (foreign) second else id))
            route.endsWith("/measurements") && query.contains("cursor=history") &&
                !query.contains("station_id") && !query.contains("from=") -> page(reading(id))
            route.endsWith("/measurements") && query.contains("metric_code=air_temperature_c") &&
                query.contains("station_id=$station") && query.contains("from=2026-12-14T08%3A15%3A00.123456Z") &&
                query.contains("to=2026-12-15T08%3A15%3A00.123456Z") ->
                """{"items":[],"next_cursor":"history"}"""
            route.endsWith("/inspection-plans/$plan") ->
                """{${summary(id).drop(1).dropLast(1)},"items":[{"rank":1,"object_type":"pasture","object_snapshot":{"name":"Пасовище"},"priority":"HIGH","score":66,"base_score":60,"trend_bonus":6,"issue_bonus":0,"reasons":[{"code":"STALE","metric_code":"air_temperature_c","candidate_score":60}],"recommended_actions":["Перевірити датчик"]}]}"""
            route.endsWith("/inspection-plans") -> page(summary(id))
            else -> { status = 404; "{}" }
        }
        val bytes = body.toByteArray()
        exchange.sendResponseHeaders(status, bytes.size.toLong())
        exchange.responseBody.use { it.write(bytes) }
    }

    @Test fun parsesRegistriesActualDecimalHistoryCursorAndPlan() = runBlocking {
        val repo = repository()
        val farms = repo.farms()
        assertEquals(listOf(first, second), farms.map { it.id })
        val overview = repo.overview(farms.first())
        assertEquals(90, overview.freshMinutes)
        assertEquals(BigDecimal("13.245"), overview.stations.single().readings.single().value)
        assertTrue(overview.water.isEmpty())
        val history = repo.history(farms.first(), station, Metric.Air, 24, time.plusNanos(123456789))
        assertEquals(1, history.readings.size)
        assertEquals(plan, repo.plans(farms.first()).single().id)
        val item = repo.plan(farms.first(), plan).items.single()
        assertEquals("HIGH", item.priority)
        assertEquals(60, item.reasons.single().candidate)
        assertEquals("Перевірити датчик", item.actions.single())
    }

    @Test fun rejectsAnotherFarmsReading() = runBlocking {
        foreign = true
        val repo = repository()
        try {
            repo.overview(repo.farms().first())
            fail("Foreign reading was accepted")
        } catch (error: AuthException) { assertEquals(AuthProblem.RESPONSE, error.problem) }
    }

    @Test fun freshnessKeepsMissingStaleEstimatedAndFutureDistinct() {
        val reading = Reading(Metric.Air, BigDecimal("0"), time, "valid", "synced")
        assertEquals(Freshness.Missing, freshness(null, time, 90))
        assertEquals(Freshness.Recent, freshness(reading, time.plusSeconds(5400), 90))
        assertEquals(Freshness.Stale, freshness(reading, time.plusSeconds(5401), 90))
        assertEquals(Freshness.Unreliable, freshness(reading.copy(timeQuality = "estimated"), time, 90))
        assertEquals(Freshness.Unreliable, freshness(reading, time.minusSeconds(1), 90))
    }

    @Test fun switchingAndLogoutDiscardLateRequests() = runBlocking {
        delayFirst = true
        val browser = FarmBrowser(this) { fail("Unexpected 401") }
        try {
            browser.open(repository())
            assertTrue(withContext(Dispatchers.IO) { entered.await(5, TimeUnit.SECONDS) })
            browser.selectFarm(second)
            assertEquals(second, browser.state.value.farm?.id)
            assertNull(browser.state.value.content)
            withTimeout(5000) { browser.state.first { it.farm?.id == second && it.content != null } }
            browser.clear()
            release.countDown()
            assertEquals(FarmState(), browser.state.value)
        } finally { browser.clear() }
    }

    @Test fun forbiddenKeepsChooserAndUnauthorizedClearsSessionData() = runBlocking {
        val expired = CompletableDeferred<Unit>()
        val browser = FarmBrowser(this) { expired.complete(Unit) }
        try {
            refuseSecond = 403
            browser.open(repository())
            withTimeout(5000) { browser.state.first { it.content != null } }
            browser.selectFarm(second)
            val denied = withTimeout(5000) { browser.state.first { it.problem == AuthProblem.FORBIDDEN } }
            assertNull(denied.content)
            assertEquals(2, denied.farms.size)
            refuseSecond = 401
            browser.show(FarmPage.Stations)
            withTimeout(5000) { expired.await() }
            assertEquals(FarmState(), browser.state.value)
        } finally { browser.clear() }
    }

    private fun page(vararg items: String) = """{"items":[${items.joinToString(",")}],"next_cursor":null}"""
    private fun farm(id: UUID) = """{"id":"$id","name":"Господарство $id","timezone":"Europe/Kyiv","role":"worker"}"""
    private fun asset(id: UUID) = """{"id":"$station","farm_id":"$id","code":"P","name":"Пасовище"}"""
    private fun station(id: UUID) = """{"id":"$station","farm_id":"$id","code":"S","name":"Станція","is_active":true,"current_deployment_id":null}"""
    private fun reading(id: UUID) = """{"farm_id":"$id","station_id":"$station","metric_code":"air_temperature_c","value":"13.245","measured_at":"2026-12-15T08:00:00Z","quality":"valid","time_quality":"synced"}"""
    private fun summary(id: UUID) = """{"id":"$plan","farm_id":"$id","as_of":"$time","created_at":"$time"}"""
}
