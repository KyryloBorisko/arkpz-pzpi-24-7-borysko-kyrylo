package ua.edu.nure.pasture.storage

import android.content.Context
import androidx.room.*
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.Flow
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.network.AuthProblem
import ua.edu.nure.pasture.repository.LocalPhoto
import ua.edu.nure.pasture.repository.sha256

@Entity(primaryKeys = ["scope", "route"])
internal data class Snapshot(val scope: String, val route: String, val json: String)

@Entity(primaryKeys = ["scope", "farm", "kind", "id"])
internal data class SyncObject(
    val scope: String, val farm: String, val kind: String, val id: String,
    val version: Int, val revision: Long, val deleted: Boolean, val json: String,
)

@Entity(primaryKeys = ["scope", "farm", "id"], indices = [Index("scope", "farm", "station", "metric", "measuredAt")])
internal data class CachedMeasurement(
    val scope: String, val farm: String, val id: String, val station: String, val metric: String,
    val measuredAt: Long, val json: String,
)

@Entity(primaryKeys = ["scope", "farm"])
internal data class SyncCheckpoint(
    val scope: String, val farm: String, val objects: Long = 0, val telemetry: Long = 0,
    val lastSuccess: Long? = null, val error: String? = null,
)

@Entity(primaryKeys = ["scope", "operationId"], indices = [Index("scope", "farm", "state", "createdAt")])
internal data class PendingOperation(
    val scope: String, val farm: String, val operationId: String, val resourceId: String, val kind: String,
    val action: String, val baseVersion: Int?, val json: String, val createdAt: Long,
    val photoId: String? = null, val photoMime: String? = null, val photoSize: Int? = null,
    val photoHash: String? = null, val capturedAt: String? = null,
    val state: String = "queued", val error: String? = null, val currentVersion: Int? = null,
)

@Dao
internal interface OfflineDao {
    @Query("SELECT json FROM Snapshot WHERE scope=:scope AND route=:route")
    suspend fun snapshot(scope: String, route: String): String?

    @Upsert suspend fun snapshot(row: Snapshot)

    @Query("SELECT * FROM SyncObject WHERE scope=:scope AND farm=:farm AND kind=:kind")
    suspend fun objects(scope: String, farm: String, kind: String): List<SyncObject>

    @Query("SELECT * FROM SyncObject WHERE scope=:scope AND farm=:farm AND kind=:kind AND id=:id")
    suspend fun objectRow(scope: String, farm: String, kind: String, id: String): SyncObject?

    @Upsert suspend fun objectRow(row: SyncObject)

    @Query("""SELECT * FROM CachedMeasurement WHERE scope=:scope AND farm=:farm AND station=:station
        AND metric=:metric AND measuredAt>=:from AND measuredAt<:to ORDER BY measuredAt, id""")
    suspend fun measurements(scope: String, farm: String, station: String, metric: String, from: Long, to: Long): List<CachedMeasurement>

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun measurements(rows: List<CachedMeasurement>)

    @Query("SELECT * FROM SyncCheckpoint WHERE scope=:scope AND farm=:farm")
    suspend fun checkpoint(scope: String, farm: String): SyncCheckpoint?

    @Query("SELECT * FROM SyncCheckpoint WHERE scope=:scope")
    fun checkpoints(scope: String): Flow<List<SyncCheckpoint>>

    @Upsert suspend fun checkpoint(row: SyncCheckpoint)

    @Query("SELECT * FROM PendingOperation WHERE scope=:scope AND farm=:farm ORDER BY createdAt, operationId")
    suspend fun queue(scope: String, farm: String): List<PendingOperation>

    @Query("SELECT * FROM PendingOperation WHERE scope=:scope ORDER BY createdAt, operationId")
    fun observeQueue(scope: String): Flow<List<PendingOperation>>

    @Query("SELECT DISTINCT farm FROM PendingOperation WHERE scope=:scope")
    suspend fun pendingFarms(scope: String): List<String>

    @Insert suspend fun enqueue(row: PendingOperation)

    @Update suspend fun update(row: PendingOperation)

    @Delete suspend fun remove(row: PendingOperation)

    @Query("SELECT * FROM RelayEntry WHERE scope=:scope AND farm=:farm AND id=:id")
    suspend fun relayEntry(scope: String, farm: String, id: String): RelayEntry?

    @Insert suspend fun insertRelay(row: RelayEntry)

    @Query("SELECT * FROM RelayEntry WHERE scope=:scope AND farm=:farm AND payload IS NOT NULL ORDER BY station,id")
    suspend fun relayPending(scope: String, farm: String): List<RelayEntry>

    @Query("SELECT DISTINCT farm FROM RelayEntry WHERE scope=:scope AND payload IS NOT NULL")
    suspend fun relayFarms(scope: String): List<String>

    @Query("UPDATE RelayEntry SET payload=NULL,error=NULL WHERE scope=:scope AND farm=:farm AND id=:id AND fingerprint=:fingerprint")
    suspend fun confirmRelay(scope: String, farm: String, id: String, fingerprint: String)

    @Query("UPDATE RelayEntry SET error=:error WHERE scope=:scope AND farm=:farm AND id=:id AND payload IS NOT NULL")
    suspend fun markRelay(scope: String, farm: String, id: String, error: String)

    @Query("""SELECT farm, station, SUM(payload IS NOT NULL) AS queued, SUM(payload IS NULL) AS confirmed,
        SUM(error IS NOT NULL) AS errors FROM RelayEntry WHERE scope=:scope GROUP BY farm,station ORDER BY farm,station""")
    fun relaySummary(scope: String): Flow<List<RelaySummary>>
}

@Database(entities = [Snapshot::class, SyncObject::class, CachedMeasurement::class, SyncCheckpoint::class,
    PendingOperation::class, RelayEntry::class], version = 2, exportSchema = true)
internal abstract class OfflineDatabase : RoomDatabase() {
    abstract fun dao(): OfflineDao

    companion object {
        @Volatile private var instance: OfflineDatabase? = null
        fun get(context: Context): OfflineDatabase = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(context.applicationContext, OfflineDatabase::class.java, "pasture-offline.db")
                .addMigrations(relayMigration).build().also { instance = it }
        }
    }
}

internal fun accountScope(origin: String, id: UUID) = sha256("$origin\n$id".toByteArray(Charsets.UTF_8))

internal class OfflineSession(private val context: Context, val scope: String, val deadline: Long) {
    val database = OfflineDatabase.get(context)
    val dao = database.dao()
    private val files = File(context.noBackupFilesDir, "pending-photos/$scope")
    val connected get() = networkAvailable(context)
    val expired get() = System.currentTimeMillis() >= deadline

    fun photoFile(id: UUID) = File(files, "$id.bin")

    suspend fun enqueue(row: PendingOperation, photo: LocalPhoto?) = withContext(Dispatchers.IO) {
        val stored = photo?.let { photoFile(it.id) }
        try {
            if (photo != null && stored != null) {
                files.mkdirs()
                val bytes = photo.file.readBytes()
                if (bytes.size != photo.size || sha256(bytes) != photo.digest) throw IOException()
                stored.outputStream().use { it.write(bytes); it.fd.sync() }
            }
            dao.enqueue(row)
        } catch (error: Exception) {
            // Якщо скасування збіглося з commit, файл має лишитися доступним команді.
            if (error is kotlinx.coroutines.CancellationException) throw error
            stored?.delete()
            throw AuthException(AuthProblem.STORAGE)
        }
    }

    suspend fun complete(row: PendingOperation) {
        dao.remove(row)
        row.photoId?.let { id -> withContext(Dispatchers.IO) { photoFile(UUID.fromString(id)).delete() } }
    }

    suspend fun merge(row: SyncObject) {
        val current = dao.objectRow(scope, row.farm, row.kind, row.id)
        if (current == null || row.version > current.version || (row.version == current.version && row.revision >= current.revision)) {
            dao.objectRow(row)
        }
    }
}

