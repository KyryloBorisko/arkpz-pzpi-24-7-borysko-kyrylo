package ua.edu.nure.pasture.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import java.time.Instant
import java.time.ZoneId
import ua.edu.nure.pasture.R
import ua.edu.nure.pasture.repository.Farm
import ua.edu.nure.pasture.repository.fieldTimeFormat
import ua.edu.nure.pasture.storage.PendingOperation
import ua.edu.nure.pasture.storage.SyncCheckpoint
import ua.edu.nure.pasture.storage.RelaySummary
import ua.edu.nure.pasture.sync.*

internal data class SyncUi(
    val queue: List<PendingOperation> = emptyList(),
    val relay: List<RelaySummary> = emptyList(),
    val checkpoints: List<SyncCheckpoint> = emptyList(),
    val running: Boolean = false,
    val cached: Boolean = false,
    val expired: Boolean = false,
) {
    val authRequired get() = expired || checkpoints.any { it.error == AUTH_REQUIRED && it.farm.isEmpty() }
}

@Composable
internal fun SyncScreen(online: Boolean, state: SyncUi, farms: List<Farm>, sync: () -> Unit, signIn: () -> Unit) {
    Text(stringResource(if (online) R.string.sync_connected else R.string.sync_offline))
    Text(stringResource(R.string.sync_waiting, state.queue.count { it.state != "conflict" }))
    Text(stringResource(R.string.sync_conflicts, state.queue.count { it.state == "conflict" }))
    Text(stringResource(R.string.ble_relay_status, state.relay.sumOf { it.queued }, state.relay.sumOf { it.confirmed }, state.relay.sumOf { it.errors }))
    val last = state.checkpoints.mapNotNull { it.lastSuccess }.maxOrNull()
    Text(if (last == null) stringResource(R.string.sync_not_run) else stringResource(R.string.sync_last,
        fieldTimeFormat.withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli(last))))
    if (state.authRequired) {
        Text(stringResource(R.string.sync_auth))
        OutlinedButton(onClick = signIn) { Text(stringResource(R.string.login)) }
    } else {
        Button(onClick = sync, enabled = !state.running) { Text(stringResource(R.string.sync_now)) }
    }
    if (state.running) LinearProgressIndicator(Modifier.fillMaxWidth())
    state.checkpoints.mapNotNull { it.error }.distinct().filter { it != AUTH_REQUIRED }.forEach { error ->
        Text(stringResource(syncError(error)), color = MaterialTheme.colorScheme.error)
    }
    for (row in state.queue) {
        val title = stringResource(if (row.kind == "inspection") R.string.completed_inspections else R.string.issues)
        val farm = farms.firstOrNull { it.id.toString() == row.farm }?.name ?: stringResource(R.string.sync_hidden_farm)
        val details = when {
            row.state == "conflict" -> stringResource(syncError(row.error ?: "VERSION_CONFLICT"))
            row.error != null -> stringResource(syncError(row.error))
            row.state == "photo" -> stringResource(R.string.inspection_saved_photo_pending)
            else -> stringResource(R.string.record_queued)
        }
        OutlinedCard(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("$title · $farm", style = MaterialTheme.typography.titleSmall)
                Text(details)
                row.currentVersion?.let { Text(stringResource(R.string.sync_current_version, it)) }
                Text(fieldTimeFormat.withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli(row.createdAt)),
                    style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

private fun syncError(code: String) = when (code) {
    ACCESS_DENIED -> R.string.error_forbidden
    TRY_AGAIN -> R.string.sync_temporary
    LOCAL_FILE_ERROR -> R.string.error_storage
    AUTH_REQUIRED -> R.string.sync_auth
    "VERSION_CONFLICT" -> R.string.field_version
    "RESOURCE_DELETED", "RESOURCE_CONFLICT", "OPERATION_REUSED" -> R.string.field_conflict
    INVALID_COMMAND, "VALIDATION_ERROR" -> R.string.field_invalid
    else -> R.string.error_response
}

