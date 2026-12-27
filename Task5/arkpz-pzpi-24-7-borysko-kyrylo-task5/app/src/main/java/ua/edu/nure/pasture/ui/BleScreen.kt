package ua.edu.nure.pasture.ui

import android.bluetooth.BluetoothAdapter
import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import ua.edu.nure.pasture.R
import ua.edu.nure.pasture.ble.*
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.repository.Farm
import ua.edu.nure.pasture.repository.Station

@Composable
internal fun BleScreen(farm: Farm, model: AuthViewModel, sync: SyncUi) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val hardware = remember(context) { AndroidBle(context) }
    var devices by remember { mutableStateOf(emptyList<NearbyStation>()) }
    var job by remember { mutableStateOf<Job?>(null) }
    var stage by remember { mutableStateOf<Int?>(null) }
    var issue by remember { mutableStateOf<Int?>(null) }
    var station by remember { mutableStateOf<Station?>(null) }
    var info by remember { mutableStateOf<StationInformation?>(null) }
    var read by remember { mutableIntStateOf(0) }
    var added by remember { mutableIntStateOf(0) }

    fun run(action: suspend () -> Unit) {
        if (job?.isActive == true) return
        issue = null
        job = scope.launch {
            try { action() }
            catch (cancel: CancellationException) { throw cancel }
            catch (error: BleException) { issue = error.problem.label() }
            catch (error: AuthException) { issue = error.problem.label() }
            catch (_: SecurityException) { issue = R.string.ble_permission }
            catch (_: android.database.sqlite.SQLiteException) { issue = R.string.error_storage }
            catch (_: IllegalStateException) { issue = R.string.ble_connection }
            finally { stage = null; job = null }
        }
    }
    fun scan() = run {
        devices = emptyList()
        stage = R.string.ble_scanning
        devices = hardware.scan()
        if (devices.isEmpty()) issue = R.string.ble_empty
    }
    val enable = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == android.app.Activity.RESULT_OK) scan() else issue = R.string.ble_disabled
    }
    fun start() {
        try {
            hardware.check(scanning = true)
            scan()
        } catch (error: BleException) {
            issue = error.problem.label()
            if (error.problem == BleProblem.Disabled) {
                try { enable.launch(Intent(BluetoothAdapter.ACTION_REQUEST_ENABLE)) }
                catch (_: ActivityNotFoundException) { issue = R.string.ble_disabled }
                catch (_: SecurityException) { issue = R.string.ble_permission }
            }
        } catch (_: SecurityException) { issue = R.string.ble_permission }
    }
    val permissions = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (bleGranted(context)) start() else issue = R.string.ble_permission
    }

    Text(stringResource(R.string.ble_title), style = MaterialTheme.typography.titleLarge)
    Text(stringResource(R.string.ble_open_hint))
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(enabled = job == null, onClick = {
            if (bleGranted(context)) start() else permissions.launch(blePermissions())
        }) { Text(stringResource(R.string.ble_find)) }
        if (job != null) TextButton(onClick = { job?.cancel() }) { Text(stringResource(R.string.cancel)) }
    }
    stage?.let {
        Text(stringResource(it))
        LinearProgressIndicator(Modifier.fillMaxWidth())
    }
    issue?.let { Text(stringResource(it), color = MaterialTheme.colorScheme.error) }
    for (device in devices) {
        OutlinedButton(modifier = Modifier.fillMaxWidth(), enabled = job == null, onClick = {
            run {
                read = 0
                added = 0
                info = null
                station = null
                stage = R.string.ble_loading_stations
                val target = model.bleTarget(farm)
                val seen = HashSet<String>()
                try {
                    hardware.connect(device, { phase ->
                        stage = when (phase) {
                            LinkStage.Connecting -> R.string.ble_connecting
                            LinkStage.Pairing -> R.string.ble_pairing
                            LinkStage.Reading -> R.string.ble_reading
                        }
                    }) { transport ->
                        BleReader(transport).transfer(farm.id, target.stations.keys, { current ->
                            info = current
                            station = target.stations[current.station]
                        }) { id, rows ->
                            added += model.saveRelayPage(target, farm.id, id, rows)
                            for (row in rows) seen.add(row.id)
                            read = seen.size
                        }
                    }
                } finally {
                    if (added > 0) model.scheduleRelay(target)
                }
            }
        }) { Text(stringResource(R.string.ble_device, device.address, device.rssi)) }
    }
    station?.let { selected ->
        Text(selected.name, style = MaterialTheme.typography.titleSmall)
        info?.let { Text(stringResource(R.string.ble_buffer, it.ready, it.pending)) }
        Text(stringResource(R.string.ble_read_count, read, added))
        val queue = sync.relay.firstOrNull { it.farm == farm.id.toString() && it.station == selected.id.toString() }
        if (queue != null) {
            Text(stringResource(R.string.ble_relay_status, queue.queued, queue.confirmed, queue.errors))
        }
    }
}

private fun BleProblem.label() = when (this) {
    BleProblem.Unsupported -> R.string.ble_unsupported
    BleProblem.Disabled -> R.string.ble_disabled
    BleProblem.Permission -> R.string.ble_permission
    BleProblem.Location -> R.string.ble_location
    BleProblem.Scan -> R.string.ble_scan_error
    BleProblem.Pairing -> R.string.ble_pair_error
    BleProblem.Connection -> R.string.ble_connection
    BleProblem.Timeout -> R.string.ble_timeout
    BleProblem.Access -> R.string.ble_access
    BleProblem.Changed -> R.string.ble_changed
    BleProblem.Storage -> R.string.ble_station_storage
    BleProblem.Protocol -> R.string.ble_protocol
    BleProblem.WrongStation -> R.string.ble_wrong_station
}

