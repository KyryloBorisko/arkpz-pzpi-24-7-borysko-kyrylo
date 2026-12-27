package ua.edu.nure.pasture.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.text.NumberFormat
import java.util.Locale
import kotlinx.coroutines.delay
import ua.edu.nure.pasture.R
import ua.edu.nure.pasture.repository.*

@Composable
internal fun FarmScreen(state: FarmState, browser: FarmBrowser, field: (@Composable (Farm) -> Unit)? = null) {
    var expanded by remember(state.farm?.id) { mutableStateOf(false) }
    val farm = state.farm
    if (farm != null) {
        Box {
            OutlinedButton(onClick = { expanded = true }) {
                Text(stringResource(R.string.current_farm, farm.name, role(farm.role)))
            }
            DropdownMenu(expanded, { expanded = false }) {
                state.farms.forEach { candidate ->
                    DropdownMenuItem(text = { Text("${candidate.name} · ${role(candidate.role)}") },
                        onClick = { expanded = false; browser.selectFarm(candidate.id) })
                }
            }
        }
    }
    if (farm != null && field != null) {
        field(farm)
        return
    }
    if (state.station != null || state.plan != null) {
        TextButton(onClick = browser::back) { Text(stringResource(R.string.back_list)) }
    }
    if (state.loading) {
        LinearProgressIndicator(Modifier.fillMaxWidth())
        return
    }
    state.problem?.let {
        Text(stringResource(it.label()), color = MaterialTheme.colorScheme.error)
        OutlinedButton(onClick = browser::retry) { Text(stringResource(R.string.retry)) }
        return
    }
    if (farm == null) {
        Text(stringResource(R.string.no_farms))
        OutlinedButton(onClick = browser::retry) { Text(stringResource(R.string.refresh)) }
        return
    }
    TextButton(onClick = browser::retry) { Text(stringResource(R.string.refresh)) }
    when (val content = state.content) {
        is FarmContent.Registry -> OverviewScreen(content.value, farm.zone)
        is FarmContent.Stations -> {
            if (content.items.isEmpty()) Text(stringResource(R.string.no_items))
            content.items.forEach { station ->
                OutlinedButton(onClick = { browser.openStation(station.id) }, modifier = Modifier.fillMaxWidth()) {
                    Text("${station.name} · ${station.code}")
                }
            }
        }
        is FarmContent.History -> HistoryScreen(content.value, farm.zone, state, browser)
        is FarmContent.Plans -> {
            if (content.items.isEmpty()) Text(stringResource(R.string.no_plans))
            content.items.forEach { plan ->
                OutlinedButton(onClick = { browser.openPlan(plan.id) }, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.plan_created, time(plan.created, farm.zone)))
                }
            }
        }
        is FarmContent.PlanDetails -> PlanScreen(content.value, farm.zone)
        null -> Unit
    }
}

@Composable
private fun role(value: String) = stringResource(if (value == "admin") R.string.admin_role else R.string.worker_role)

@Composable
private fun Panel(title: String, content: @Composable ColumnScope.() -> Unit) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            content()
        }
    }
}

@Composable
private fun OverviewScreen(value: Overview, zone: ZoneId) {
    val now by produceState(Instant.now()) {
        while (true) { delay(60_000); this.value = Instant.now() }
    }
    Panel(stringResource(R.string.pastures)) {
        if (value.pastures.isEmpty()) Text(stringResource(R.string.no_items))
        value.pastures.forEach { Text("${it.name} · ${it.code}") }
    }
    Panel(stringResource(R.string.water_points)) {
        if (value.water.isEmpty()) Text(stringResource(R.string.no_items))
        value.water.forEach { Text("${it.name} · ${it.code}") }
    }
    Text(stringResource(R.string.stations), style = MaterialTheme.typography.titleLarge)
    Text(stringResource(R.string.fresh_threshold, value.freshMinutes))
    if (value.stations.isEmpty()) Text(stringResource(R.string.no_items))
    value.stations.forEach { entry ->
        Panel("${entry.station.name} · ${entry.station.code}") {
            StationStatus(entry.station)
            Metric.entries.forEach { metric ->
                val reading = entry.readings.find { it.metric == metric }
                val freshness = freshness(reading, now, value.freshMinutes)
                Text(metric.label(), style = MaterialTheme.typography.labelLarge)
                if (reading != null) {
                    Text(stringResource(R.string.measurement_value, number(reading.value), metric.unit, time(reading.time, zone)))
                }
                Text(stringResource(when (freshness) {
                    Freshness.Missing -> R.string.no_measurements
                    Freshness.Stale -> R.string.stale_reading
                    Freshness.Recent -> R.string.fresh_reading
                    Freshness.Unreliable -> R.string.unreliable_reading
                }), color = if (freshness == Freshness.Recent) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun StationStatus(station: Station) {
    Text(stringResource(if (station.active) R.string.station_active else R.string.station_inactive))
    Text(stringResource(if (station.deployed) R.string.station_deployed else R.string.station_not_deployed))
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun HistoryScreen(data: StationHistory, zone: ZoneId, state: FarmState, browser: FarmBrowser) {
    var visible by remember(data) { mutableIntStateOf(20) }
    Panel("${data.station.name} · ${data.station.code}") { StationStatus(data.station) }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Metric.entries.forEach { metric ->
            FilterChip(state.metric == metric, { browser.stationFilter(metric, state.hours) }, { Text(metric.label()) })
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        FilterChip(state.hours == 24L, { browser.stationFilter(state.metric, 24) }, { Text(stringResource(R.string.day)) })
        FilterChip(state.hours == 168L, { browser.stationFilter(state.metric, 168) }, { Text(stringResource(R.string.week)) })
    }
    if (data.readings.isEmpty()) {
        Text(stringResource(R.string.no_measurements))
        return
    }
    Chart(data, zone, state.metric)
    Panel(stringResource(R.string.history_count, data.readings.size)) {
        Text(stringResource(R.string.history_preview, minOf(visible, data.readings.size)))
        data.readings.asReversed().take(visible).forEach {
            Text(stringResource(R.string.measurement_value, number(it.value), it.metric.unit, time(it.time, zone)))
            if (it.quality != "valid" || it.timeQuality != "synced") Text(stringResource(R.string.unreliable_reading))
        }
        if (visible < data.readings.size) TextButton(onClick = { visible += 20 }) {
            Text(stringResource(R.string.more_history))
        }
    }
}

@Composable
private fun Chart(data: StationHistory, zone: ZoneId, metric: Metric) {
    val chartPoints = remember(data) {
        data.readings.filter { it.quality == "valid" && it.timeQuality == "synced" }
    }
    Panel(metric.label()) {
        if (chartPoints.isEmpty()) {
            Text(stringResource(R.string.chart_no_usable))
            return@Panel
        }
        val min = chartPoints.minOf { it.value }
        val max = chartPoints.maxOf { it.value }
        val caption = stringResource(R.string.chart_range, number(min), number(max), metric.unit)
        Text(caption)
        val line = MaterialTheme.colorScheme.primary
        val axis = MaterialTheme.colorScheme.outline
        Canvas(Modifier.fillMaxWidth().height(140.dp).semantics { contentDescription = caption }) {
            val range = (max - min).toDouble()
            val seconds = Duration.between(data.from, data.to).toMillis().coerceAtLeast(1)
            fun point(reading: Reading): Offset {
                val x = Duration.between(data.from, reading.time).toMillis().toDouble() / seconds
                val y = if (range == 0.0) 0.5 else (reading.value - min).toDouble() / range
                return Offset((x.toFloat().coerceIn(0f, 1f) * size.width), (1f - y.toFloat()) * size.height)
            }
            drawLine(axis, Offset(0f, size.height), Offset(size.width, size.height))
            var previous: Offset? = null
            chartPoints.forEach {
                val current = point(it)
                previous?.let { start -> drawLine(line, start, current, strokeWidth = 2.dp.toPx()) }
                drawCircle(line, 2.dp.toPx(), current)
                previous = current
            }
        }
        Text(stringResource(R.string.chart_time, time(data.from, zone), time(data.to, zone)))
        Text(stringResource(R.string.chart_synced))
    }
}

@Composable
private fun PlanScreen(plan: Plan, zone: ZoneId) {
    Text(stringResource(R.string.plan_as_of, time(plan.summary.asOf, zone)))
    if (plan.items.isEmpty()) Text(stringResource(R.string.no_items))
    plan.items.forEach { item ->
        val type = stringResource(if (item.type == "water_point") R.string.water_point else R.string.pasture)
        Panel(stringResource(R.string.plan_item, item.rank, item.name ?: type)) {
            Text(stringResource(R.string.plan_score, priority(item.priority), item.score), color = MaterialTheme.colorScheme.primary)
            Text(stringResource(R.string.score_breakdown, item.base, item.trend, item.issues))
            if (item.reasons.isEmpty()) Text(stringResource(R.string.no_reasons))
            item.reasons.forEach { reason ->
                val label = reasonLabel(reason.code)
                val suffix = reason.metric?.let { " · ${it.label()}" }.orEmpty()
                val points = when {
                    reason.candidate != null -> stringResource(R.string.score_candidate, reason.candidate)
                    reason.bonus != null -> stringResource(R.string.score_bonus, reason.bonus)
                    else -> ""
                }
                Text("$label$suffix$points")
            }
            if (item.actions.isEmpty()) Text(stringResource(R.string.no_actions))
            else {
                Text(stringResource(R.string.recommendations), style = MaterialTheme.typography.labelLarge)
                item.actions.forEach { Text(it) }
            }
        }
    }
}

@Composable private fun priority(code: String) = stringResource(when (code) {
    "CRITICAL" -> R.string.priority_critical
    "HIGH" -> R.string.priority_high
    "MEDIUM" -> R.string.priority_medium
    "LOW" -> R.string.priority_low
    "NONE" -> R.string.priority_none
    else -> R.string.priority_unknown
})
@Composable private fun reasonLabel(code: String) = stringResource(when (code) {
    "STALE" -> R.string.stale_reading
    "NO_DATA" -> R.string.no_measurements
    "BELOW_MINIMUM" -> R.string.below_minimum
    "ABOVE_MAXIMUM" -> R.string.above_maximum
    "ADVERSE_TREND" -> R.string.adverse_trend
    "UNRESOLVED_ISSUE" -> R.string.unresolved_issue
    else -> R.string.reason_unknown
})
@Composable private fun Metric.label() = stringResource(when (this) {
    Metric.Air -> R.string.temperature
    Metric.Soil -> R.string.soil
    Metric.Water -> R.string.water_level
})
private val uk = Locale.forLanguageTag("uk-UA")
private fun time(value: Instant, zone: ZoneId) = DateTimeFormatter.ofPattern("dd.MM.uuuu HH:mm XXX", uk).withZone(zone).format(value)
private fun number(value: Number) = NumberFormat.getNumberInstance(uk).apply {
    maximumFractionDigits = 2
    minimumFractionDigits = 2
}.format(value)
