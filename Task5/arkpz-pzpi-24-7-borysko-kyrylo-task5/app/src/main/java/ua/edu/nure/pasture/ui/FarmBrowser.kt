package ua.edu.nure.pasture.ui

import java.util.UUID
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.network.AuthProblem
import ua.edu.nure.pasture.repository.*

enum class FarmPage { Overview, Stations, Inspections }
sealed interface FarmContent {
    data class Registry(val value: Overview) : FarmContent
    data class Stations(val items: List<Station>) : FarmContent
    data class History(val value: StationHistory) : FarmContent
    data class Plans(val items: List<PlanSummary>) : FarmContent
    data class PlanDetails(val value: Plan) : FarmContent
}

data class FarmState(
    val farms: List<Farm> = emptyList(),
    val farm: Farm? = null,
    val page: FarmPage = FarmPage.Overview,
    val content: FarmContent? = null,
    val loading: Boolean = false,
    val problem: AuthProblem? = null,
    val station: UUID? = null,
    val plan: UUID? = null,
    val metric: Metric = Metric.Air,
    val hours: Long = 24,
)

/** Серіалізує переходи на головному потоці й відкидає відповіді попереднього запиту. */
internal class FarmBrowser(private val scope: CoroutineScope, private val expired: () -> Unit) {
    private val mutable = MutableStateFlow(FarmState())
    val state = mutable.asStateFlow()
    private var repository: FarmRepository? = null
    private var generation = 0L
    private var job: Job? = null

    fun open(repo: FarmRepository) {
        clear()
        repository = repo
        loadFarms()
    }

    fun clear() {
        generation++
        job?.cancel()
        repository = null
        mutable.value = FarmState()
    }

    fun selectFarm(id: UUID) {
        val farm = mutable.value.farms.find { it.id == id } ?: return
        if (farm.id == mutable.value.farm?.id) return
        load(mutable.value.copy(farm = farm, station = null, plan = null, hours = 24, metric = Metric.Air))
    }

    fun show(page: FarmPage) {
        if (page != mutable.value.page) load(mutable.value.copy(page = page, station = null, plan = null))
    }

    fun openStation(id: UUID) {
        val stations = mutable.value.content as? FarmContent.Stations ?: return
        if (stations.items.any { it.id == id }) load(mutable.value.copy(station = id, metric = Metric.Air, hours = 24))
    }

    fun openPlan(id: UUID) {
        val plans = mutable.value.content as? FarmContent.Plans ?: return
        if (plans.items.any { it.id == id }) load(mutable.value.copy(plan = id))
    }

    fun stationFilter(metric: Metric, hours: Long) {
        if (mutable.value.station != null) load(mutable.value.copy(metric = metric, hours = hours))
    }

    fun back() = load(mutable.value.copy(station = null, plan = null))
    fun retry() {
        if (mutable.value.farm == null || mutable.value.problem == AuthProblem.FORBIDDEN) loadFarms()
        else load(mutable.value)
    }

    private fun loadFarms() {
        val next = FarmState(page = mutable.value.page, loading = true)
        launch(next, after = ::load) { repo ->
            val farms = repo.farms()
            next.copy(farms = farms, farm = farms.firstOrNull())
        }
    }

    private fun load(state: FarmState) {
        val next = state.copy(content = null, loading = true, problem = null)
        // Під час початкового A03 зміна вкладки лише оновлює цільову вкладку і запускає A03 знову.
        if (next.farm == null && mutable.value.loading) {
            mutable.value = next
            loadFarms()
        } else launch(next) { repo -> next.copy(content = content(repo, next)) }
    }

    private suspend fun content(repo: FarmRepository, state: FarmState): FarmContent? {
        val farm = state.farm ?: return null
        return when (state.page) {
            FarmPage.Overview -> FarmContent.Registry(repo.overview(farm))
            FarmPage.Stations -> state.station?.let { FarmContent.History(repo.history(farm, it, state.metric, state.hours)) }
                ?: FarmContent.Stations(repo.stations(farm))
            FarmPage.Inspections -> state.plan?.let { FarmContent.PlanDetails(repo.plan(farm, it)) }
                ?: FarmContent.Plans(repo.plans(farm))
        }
    }

    private fun launch(next: FarmState, after: ((FarmState) -> Unit)? = null, fetch: suspend (FarmRepository) -> FarmState) {
        val repo = repository ?: return
        val id = ++generation
        job?.cancel()
        mutable.value = next
        job = scope.launch {
            try {
                val result = fetch(repo)
                if (generation == id) {
                    mutable.value = result.copy(loading = false)
                    if (result.farm != null) after?.invoke(result)
                }
            } catch (error: AuthException) {
                if (generation == id) {
                    if (error.problem == AuthProblem.UNAUTHORIZED) {
                        clear()
                        expired()
                    } else {
                        mutable.value = next.copy(loading = false, problem = error.problem)
                    }
                }
            }
        }
    }
}
