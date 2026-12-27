package ua.edu.nure.pasture.storage

import androidx.room.Entity
import androidx.room.Index
import androidx.room.migration.Migration
import androidx.room.withTransaction
import androidx.sqlite.db.SupportSQLiteDatabase
import java.util.UUID
import ua.edu.nure.pasture.ble.BleException
import ua.edu.nure.pasture.ble.BleProblem
import ua.edu.nure.pasture.ble.SignedMeasurement
import ua.edu.nure.pasture.repository.sha256

@Entity(primaryKeys = ["scope", "farm", "id"], indices = [Index("scope", "farm", "station")])
internal data class RelayEntry(
    val scope: String, val farm: String, val id: String, val station: String,
    val fingerprint: String, val payload: String?, val error: String? = null,
)

internal data class RelaySummary(val farm: String, val station: String, val queued: Int, val confirmed: Int, val errors: Int)

internal val relayMigration = object : Migration(1, 2) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("""CREATE TABLE IF NOT EXISTS RelayEntry (
            scope TEXT NOT NULL, farm TEXT NOT NULL, id TEXT NOT NULL, station TEXT NOT NULL,
            fingerprint TEXT NOT NULL, payload TEXT, error TEXT, PRIMARY KEY(scope, farm, id))""")
        db.execSQL("CREATE INDEX IF NOT EXISTS index_RelayEntry_scope_farm_station ON RelayEntry(scope, farm, station)")
    }
}

internal class RelayQueue(private val local: OfflineSession) {
    suspend fun savePage(farm: UUID, station: UUID, rows: List<SignedMeasurement>): Int =
        local.database.withTransaction {
            var inserted = 0
            for (row in rows) {
                val farmId = farm.toString()
                val stationId = station.toString()
                val fingerprint = sha256("$stationId\n${row.json}".toByteArray(Charsets.UTF_8))
                val previous = local.dao.relayEntry(local.scope, farmId, row.id)
                if (previous == null) {
                    local.dao.insertRelay(RelayEntry(local.scope, farmId, row.id, stationId, fingerprint, row.json))
                    inserted++
                } else if (previous.station != stationId || previous.fingerprint != fingerprint) {
                    throw BleException(BleProblem.Protocol)
                }
            }
            inserted
        }

    suspend fun acknowledge(rows: List<RelayEntry>) = local.database.withTransaction {
        for (row in rows) local.dao.confirmRelay(row.scope, row.farm, row.id, row.fingerprint)
    }
}

