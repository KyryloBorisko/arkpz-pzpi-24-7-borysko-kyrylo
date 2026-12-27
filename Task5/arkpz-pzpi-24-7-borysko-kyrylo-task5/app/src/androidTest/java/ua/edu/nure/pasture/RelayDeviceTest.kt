package ua.edu.nure.pasture

import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.work.WorkInfo
import androidx.work.WorkManager
import java.util.UUID
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import ua.edu.nure.pasture.ble.BleReader
import ua.edu.nure.pasture.network.AuthApi
import ua.edu.nure.pasture.repository.AuthRepository
import ua.edu.nure.pasture.storage.*
import ua.edu.nure.pasture.sync.requestSync
import ua.edu.nure.pasture.sync.workName

@RunWith(AndroidJUnit4::class)
class RelayDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext

    @Test fun versionOneDatabaseMigratesWithoutLosingFieldQueue() = runBlocking {
        val name = "migration-${UUID.randomUUID()}.db"
        val schema = JSONObject(asset("ua.edu.nure.pasture.storage.OfflineDatabase/1.json")).getJSONObject("database")
        try {
            val file = context.getDatabasePath(name)
            file.parentFile?.mkdirs()
            SQLiteDatabase.openOrCreateDatabase(file, null).use { initial ->
                for (entity in schema.getJSONArray("entities").rows()) {
                    val table = entity.getString("tableName")
                    initial.execSQL(entity.getString("createSql").replace("\${TABLE_NAME}", table))
                    for (index in entity.optJSONArray("indices").rows()) {
                        initial.execSQL(index.getString("createSql").replace("\${TABLE_NAME}", table))
                    }
                }
                val setup = schema.getJSONArray("setupQueries")
                for (index in 0 until setup.length()) initial.execSQL(setup.getString(index))
                initial.execSQL("""INSERT INTO PendingOperation
                    (scope,farm,operationId,resourceId,kind,action,json,createdAt,state)
                    VALUES ('legacy','farm','operation','resource','inspection','create','{}',1,'queued')""")
                initial.version = 1
            }
            val updated = Room.databaseBuilder(context, OfflineDatabase::class.java, name).addMigrations(relayMigration).build()
            try {
                assertEquals("operation", updated.dao().queue("legacy", "farm").single().operationId)
                assertTrue(updated.dao().relayPending("legacy", "farm").isEmpty())
            } finally { updated.close() }
        } finally {
            context.deleteDatabase(name)
        }
        Unit
    }

    @Test fun task4PagesPersistAndRepeatedReadingIsScoped() = runBlocking {
        val first = OfflineSession(context, UUID.randomUUID().toString(), System.currentTimeMillis() + 60_000)
        val other = OfflineSession(context, UUID.randomUUID().toString(), System.currentTimeMillis() + 60_000)
        val firstQueue = RelayQueue(first)
        assertEquals(2, load(firstQueue))
        assertEquals(0, load(firstQueue))
        val db = Room.databaseBuilder(context, OfflineDatabase::class.java, "pasture-offline.db")
            .addMigrations(relayMigration).build()
        val reopened = try {
            assertTrue(db.dao().relayPending(other.scope, vectorFarm.toString()).isEmpty())
            assertTrue(db.dao().relayPending(first.scope, UUID.randomUUID().toString()).isEmpty())
            db.dao().relayPending(first.scope, vectorFarm.toString()).also { assertEquals(2, it.size) }
        } finally { db.close() }
        firstQueue.acknowledge(reopened.take(1))
        assertEquals(1, first.dao.relayPending(first.scope, vectorFarm.toString()).size)
        assertEquals(0, load(firstQueue))
        assertEquals(1, first.dao.relayPending(first.scope, vectorFarm.toString()).size)
    }

    @Test fun workManagerRelaysCppMeasurementsToA24() = runBlocking {
        val args = InstrumentationRegistry.getArguments()
        val origin = args.getString("relayOrigin")
        val email = args.getString("relayEmail")
        val password = args.getString("relayPassword")
        assumeTrue(origin != null && email != null && password != null)
        val store = KeystoreSessionStore(context)
        val auth = AuthRepository(AuthApi(), store, true,
            local = { host, user, deadline -> OfflineSession(context, accountScope(host, user), deadline) })
        try {
            val address = auth.saveAddress(requireNotNull(origin))
            val account = auth.login(address, requireNotNull(email), requireNotNull(password))
            val local = requireNotNull(account.farms.local)
            assertEquals(2, load(RelayQueue(local)))
            requestSync(context, local.scope)
            withTimeout(85_000) {
                WorkManager.getInstance(context).getWorkInfosForUniqueWorkFlow(workName(local.scope))
                    .first { rows -> rows.any { it.state.isFinished } }
            }
            val summary = local.dao.relaySummary(local.scope).first().single()
            assertEquals(0, summary.queued)
            assertEquals(2, summary.confirmed)
            assertEquals(0, load(RelayQueue(local)))
        } finally {
            auth.logout()
        }
    }

    private suspend fun load(queue: RelayQueue): Int {
        val fixture = JSONArray(asset("task4-ble-frames.json")).getJSONObject(0)
        var inserted = 0
        BleReader(VectorTransport(fixture)).transfer(vectorFarm, setOf(vectorStation), {}) { station, rows ->
            inserted += queue.savePage(vectorFarm, station, rows)
        }
        return inserted
    }

    private fun asset(path: String) = instrumentation.context.assets.open(path).bufferedReader().use { it.readText() }
}

