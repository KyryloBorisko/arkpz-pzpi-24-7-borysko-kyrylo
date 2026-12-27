package ua.edu.nure.pasture.ui

import android.app.Application
import java.util.UUID
import ua.edu.nure.pasture.ble.SignedMeasurement
import ua.edu.nure.pasture.repository.Farm
import ua.edu.nure.pasture.repository.FarmRepository
import ua.edu.nure.pasture.repository.Station
import ua.edu.nure.pasture.storage.RelayQueue
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import androidx.work.WorkInfo
import androidx.work.WorkManager
import kotlinx.coroutines.flow.update
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import ua.edu.nure.pasture.BuildConfig
import ua.edu.nure.pasture.network.AuthApi
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.network.AuthProblem
import ua.edu.nure.pasture.repository.AuthRepository
import ua.edu.nure.pasture.repository.SignedIn
import ua.edu.nure.pasture.storage.KeystoreSessionStore
import ua.edu.nure.pasture.storage.OfflineSession
import ua.edu.nure.pasture.storage.accountScope
import ua.edu.nure.pasture.storage.networkAvailable
import ua.edu.nure.pasture.sync.requestSync
import ua.edu.nure.pasture.sync.workName

data class AuthState(
    val origin: String = "",
    val account: String? = null,
    val busy: Boolean = true,
    val problem: AuthProblem? = null,
)

internal data class BleTarget(val session: OfflineSession, val farm: UUID, val stations: Map<UUID, Station>)

class AuthViewModel(private val application: Application) : AndroidViewModel(application) {
    private val repository = AuthRepository(AuthApi(), KeystoreSessionStore(application), BuildConfig.DEBUG,
        local = { origin, id, deadline -> OfflineSession(application, accountScope(origin, id), deadline) })
    private val synchronization = MutableStateFlow(SyncUi())
    internal val syncState = synchronization.asStateFlow()
    private val connection = MutableStateFlow(networkAvailable(application))
    internal val online = connection.asStateFlow()
    private var active: OfflineSession? = null
    private var farms: FarmRepository? = null
    private var observations: Job? = null
    private val manager = application.getSystemService(ConnectivityManager::class.java)
    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onLost(network: Network) { connection.value = false }
        override fun onCapabilitiesChanged(network: Network, capabilities: NetworkCapabilities) {
            connection.value = capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
        }
    }
    private val mutable = MutableStateFlow(AuthState())
    val state = mutable.asStateFlow()
    private var expiry: Job? = null
    internal val farmBrowser = FarmBrowser(viewModelScope, ::invalidateSession)

    internal val fieldBrowser = FieldBrowser(viewModelScope, { requestSync(application, it) }, ::invalidateSession)

    init {
        manager.registerDefaultNetworkCallback(networkCallback)
        viewModelScope.launch {
            try {
                val origin = repository.address()
                mutable.value = mutable.value.copy(origin = origin)
                repository.restore(origin, offline = !connection.value)?.let(::activate)
            } catch (error: AuthException) {
                mutable.value = mutable.value.copy(problem = error.problem)
            } finally {
                mutable.value = mutable.value.copy(busy = false)
            }
        }
    }

    fun login(username: String, password: String) = perform {
        activate(repository.login(mutable.value.origin, username, password))
    }

    fun saveAddress(address: String) = perform {
        val previous = mutable.value.origin
        val origin = repository.saveAddress(address)
        if (previous != origin) {
            farmBrowser.clear()
            fieldBrowser.clear()
            stopObservation()
            expiry?.cancel()
            mutable.value = mutable.value.copy(origin = origin, account = null)
        }
    }

    fun logout() = perform {
        repository.logout()
        farmBrowser.clear()
        fieldBrowser.clear()
        stopObservation()
        expiry?.cancel()
        mutable.value = mutable.value.copy(account = null)
    }

    private fun activate(session: SignedIn) {
        mutable.value = mutable.value.copy(account = session.profile.displayName, problem = null)
        farmBrowser.open(session.farms)
        fieldBrowser.open(session.farms.field)
        val local = session.farms.local ?: return
        active = local
        farms = session.farms
        observations?.cancel()
        observations = viewModelScope.launch {
            launch { local.dao.relaySummary(local.scope).collect { rows -> synchronization.update { it.copy(relay = rows) } } }
            launch { local.dao.observeQueue(local.scope).collect { rows -> synchronization.update { it.copy(queue = rows) } } }
            launch { local.dao.checkpoints(local.scope).collect { rows -> synchronization.update { it.copy(checkpoints = rows) } } }
            launch {
                WorkManager.getInstance(application).getWorkInfosForUniqueWorkFlow(workName(local.scope)).collect { work ->
                    synchronization.update { state -> state.copy(running = work.any { it.state == WorkInfo.State.RUNNING }) }
                }
            }
            launch { session.farms.cache?.used?.collect { used -> synchronization.update { it.copy(cached = used) } } }
        }
        expiry?.cancel()
        synchronization.update { it.copy(expired = local.expired) }
        expiry = viewModelScope.launch {
            delay(session.remainingMillis)
            synchronization.update { it.copy(expired = true) }
        }
        if (!local.expired) requestSync(application, local.scope)
    }

    internal fun syncNow() {
        val local = active ?: return
        if (!synchronization.value.authRequired) requestSync(application, local.scope)
    }

    internal suspend fun bleTarget(farm: Farm): BleTarget {
        val session = active ?: throw AuthException(AuthProblem.UNAUTHORIZED)
        val repository = farms ?: throw AuthException(AuthProblem.UNAUTHORIZED)
        if (farmBrowser.state.value.farm?.id != farm.id) throw AuthException(AuthProblem.FORBIDDEN)
        val stations = repository.stations(farm).associateBy { it.id }
        if (active !== session) throw AuthException(AuthProblem.UNAUTHORIZED)
        return BleTarget(session, farm.id, stations)
    }

    internal suspend fun saveRelayPage(target: BleTarget, farm: UUID, station: UUID, rows: List<SignedMeasurement>): Int {
        if (active !== target.session) throw AuthException(AuthProblem.UNAUTHORIZED)
        if (target.farm != farm || farmBrowser.state.value.farm?.id != farm || station !in target.stations) {
            throw AuthException(AuthProblem.FORBIDDEN)
        }
        return RelayQueue(target.session).savePage(farm, station, rows)
    }

    internal fun scheduleRelay(target: BleTarget) {
        if (active === target.session && !synchronization.value.authRequired) requestSync(application, target.session.scope)
    }

    private fun stopObservation() {
        observations?.cancel()
        active?.let { WorkManager.getInstance(application).cancelUniqueWork(workName(it.scope)) }
        active = null
        farms = null
        synchronization.value = SyncUi()
    }

    override fun onCleared() {
        manager.unregisterNetworkCallback(networkCallback)
        super.onCleared()
    }

    private fun invalidateSession() {
        farmBrowser.clear()
        fieldBrowser.clear()
        stopObservation()
        expiry?.cancel()
        mutable.value = mutable.value.copy(account = null, busy = true, problem = AuthProblem.UNAUTHORIZED)
        viewModelScope.launch {
            try { repository.logout() }
            catch (error: AuthException) { mutable.value = mutable.value.copy(problem = error.problem) }
            finally { mutable.value = mutable.value.copy(busy = false) }
        }
    }

    private fun perform(operation: suspend () -> Unit) {
        if (mutable.value.busy) return
        mutable.value = mutable.value.copy(busy = true, problem = null)
        viewModelScope.launch {
            try { operation() }
            catch (error: AuthException) { mutable.value = mutable.value.copy(problem = error.problem) }
            finally { mutable.value = mutable.value.copy(busy = false) }
        }
    }
}
