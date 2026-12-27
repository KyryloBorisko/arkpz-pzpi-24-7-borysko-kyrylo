package ua.edu.nure.pasture.sync

import android.content.Context
import androidx.work.*
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import ua.edu.nure.pasture.BuildConfig
import ua.edu.nure.pasture.network.*
import ua.edu.nure.pasture.repository.FarmRepository
import ua.edu.nure.pasture.storage.*

internal fun workName(scope: String) = "pasture-sync-$scope"

internal fun requestSync(context: Context, scope: String) {
    val request = OneTimeWorkRequestBuilder<SyncWorker>()
        .setInputData(workDataOf("scope" to scope))
        .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
        .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
        .build()
    // Один ланцюг на обліковий запис. Новий запис наприкінці роботи теж матиме наступний запуск.
    WorkManager.getInstance(context).enqueueUniqueWork(workName(scope), ExistingWorkPolicy.APPEND_OR_REPLACE, request)
}

class SyncWorker(context: Context, parameters: WorkerParameters) : CoroutineWorker(context, parameters) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val scope = inputData.getString("scope") ?: return@withContext Result.failure()
        val store = KeystoreSessionStore(applicationContext)
        val address = store.address()
        val saved = store.read(address) ?: return@withContext Result.success()
        val id = saved.userId?.let(UUID::fromString) ?: return@withContext Result.success()
        if (accountScope(address, id) != scope) return@withContext Result.success()
        val local = OfflineSession(applicationContext, scope, saved.deadline)
        suspend fun mark(code: String?) {
            local.dao.checkpoint(SyncCheckpoint(scope, "", error = code))
        }
        fun currentSession() {
            if (local.expired || store.address() != address || store.read(address)?.bearer != saved.bearer) {
                throw AuthException(AuthProblem.UNAUTHORIZED)
            }
        }
        try {
            currentSession()
            val server = ServerAddress.parse(address, BuildConfig.DEBUG)
            val api = AuthApi()
            if (api.profile(server, saved.bearer).id != id) throw AuthException(AuthProblem.UNAUTHORIZED)
            mark(null)
            val retry = SyncEngine(FarmRepository(api, server, saved.bearer, local), local, ::currentSession).run()
            if (retry) Result.retry() else Result.success()
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (error: AuthException) {
            val code = failure(error)
            if (store.address() == address && store.read(address)?.bearer == saved.bearer) mark(code)
            if (code == TRY_AGAIN) Result.retry() else Result.success()
        } catch (_: IllegalArgumentException) {
            mark(PROTOCOL_ERROR)
            Result.success()
        }
    }
}

