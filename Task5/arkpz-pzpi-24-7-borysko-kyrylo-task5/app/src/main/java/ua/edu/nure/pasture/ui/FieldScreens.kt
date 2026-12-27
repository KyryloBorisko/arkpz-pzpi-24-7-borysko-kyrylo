package ua.edu.nure.pasture.ui

import android.Manifest
import android.content.ActivityNotFoundException
import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import java.io.File
import java.io.IOException
import java.time.Instant
import java.time.ZoneId
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import ua.edu.nure.pasture.R
import ua.edu.nure.pasture.network.AuthException
import ua.edu.nure.pasture.repository.*

@Composable
internal fun FieldScreen(farm: Farm, page: FieldPage, state: FieldState, browser: FieldBrowser) {
    LaunchedEffect(farm, page) { browser.show(farm, page) }
    if (state.farm != farm || state.page != page) {
        LinearProgressIndicator(Modifier.fillMaxWidth())
        return
    }
    var creating by remember { mutableStateOf(false) }
    if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (state.queuedLocally) Text(stringResource(R.string.record_queued), color = MaterialTheme.colorScheme.primary)
    state.error?.let { Text(stringResource(it.fieldLabel()), color = MaterialTheme.colorScheme.error) }
    if (page == FieldPage.Inspections && state.pendingInspection != null) {
        RetryCard(state.inspectionSaved, state.busy, browser::retryInspection, browser::discardInspection)
        return
    }
    if (page == FieldPage.Issues && state.pendingIssue != null) {
        RetryCard(false, state.busy, browser::retryIssue, browser::discardIssue)
        return
    }
    if (creating) {
        if (page == FieldPage.Inspections) {
            InspectionForm(farm, state.targets.filter { it.kind != TargetKind.Station }) { draft ->
                browser.submit(draft)
                creating = false
            }
        } else IssueForm(state.targets) { draft ->
            browser.submit(draft)
            creating = false
        }
        TextButton(onClick = { creating = false }) { Text(stringResource(R.string.cancel)) }
        return
    }
    if (state.inspection != null) {
        TextButton(onClick = browser::reload, enabled = !state.busy) { Text(stringResource(R.string.back_list)) }
        InspectionView(state, farm.zone, browser)
        return
    }
    if (state.issue != null) {
        TextButton(onClick = browser::reload, enabled = !state.busy) { Text(stringResource(R.string.back_list)) }
        IssueView(state.issue, state, farm.zone, browser)
        return
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(onClick = { creating = true }, enabled = !state.busy && state.error == null &&
            state.targets.any { page == FieldPage.Issues || it.kind != TargetKind.Station }) {
            Text(stringResource(if (page == FieldPage.Issues) R.string.new_issue else R.string.new_inspection))
        }
        TextButton(onClick = browser::reload, enabled = !state.busy) { Text(stringResource(R.string.refresh)) }
    }
    if (state.busy) return
    if (page == FieldPage.Inspections) {
        if (state.inspections.isEmpty() && state.error == null) Text(stringResource(R.string.no_items))
        state.inspections.forEach { row ->
            OutlinedButton(onClick = { browser.openInspection(row.id) }, modifier = Modifier.fillMaxWidth()) {
                Text("${state.name(row.water ?: row.pasture)} · ${date(row.time, farm.zone)} · ${result(row.result)}")
            }
        }
    } else {
        if (state.issues.isEmpty() && state.error == null) Text(stringResource(R.string.no_items))
        state.issues.forEach { row ->
            OutlinedButton(onClick = { browser.openIssue(row.id) }, modifier = Modifier.fillMaxWidth()) {
                Text("${row.title} · ${status(row.status)}")
            }
        }
    }
}

@Composable private fun RetryCard(saved: Boolean, busy: Boolean, retry: () -> Unit, discard: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    Text(stringResource(if (saved) R.string.inspection_saved_photo_pending else R.string.field_pending))
    Button(onClick = retry, enabled = !busy) { Text(stringResource(R.string.retry)) }
    TextButton(onClick = { confirm = true }, enabled = !busy) { Text(stringResource(R.string.discard_attempt)) }
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, text = { Text(stringResource(R.string.discard_warning)) },
        confirmButton = { TextButton(onClick = { confirm = false; discard() }) { Text(stringResource(R.string.discard_attempt)) } },
        dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.cancel)) } })
}

@Composable
private fun InspectionForm(farm: Farm, targets: List<FieldTarget>, submit: (InspectionDraft) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val draftId = rememberSaveable { UUID.randomUUID().toString() }
    var selected by rememberSaveable { mutableStateOf("") }
    val target = targets.firstOrNull { it.id.toString() == selected }
    var timeText by rememberSaveable { mutableStateOf(date(utcNow(), farm.zone)) }
    val time = fieldTime(timeText, farm.zone)
    var resultCode by rememberSaveable { mutableStateOf("") }
    val choice = InspectionResult.entries.firstOrNull { it.wire == resultCode }
    var comment by rememberSaveable { mutableStateOf("") }
    var latitude by rememberSaveable { mutableStateOf<String?>(null) }
    var longitude by rememberSaveable { mutableStateOf<String?>(null) }
    val coordinates = latitude?.let { lat -> longitude?.let { Coordinates(lat, it) } }
    var problem by remember { mutableStateOf<Int?>(null) }
    var locating by remember { mutableStateOf(false) }
    var importing by remember { mutableStateOf(false) }
    var attachment by remember { mutableStateOf<LocalPhoto?>(null) }
    var cameraId by rememberSaveable { mutableStateOf<String?>(null) }
    DisposableEffect(Unit) {
        onDispose { attachment?.file?.delete() }
    }

    fun findLocation() {
        problem = null
        locating = true
        scope.launch {
            try {
                val fix = currentCoordinates(context)
                latitude = fix.latitude
                longitude = fix.longitude
            } catch (error: FieldDeviceException) {
                problem = error.messageId
            } finally { locating = false }
        }
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { permissions ->
        if (permissions.values.any { it }) findLocation() else problem = R.string.gps_permission
    }
    fun import(uri: Uri, camera: File? = null) {
        importing = true
        problem = null
        scope.launch {
            try {
                val photo = preparePhoto(context, uri, if (camera == null) null else utcNow())
                attachment?.file?.delete()
                attachment = photo
            } catch (error: FieldDeviceException) {
                problem = error.messageId
            } catch (_: IOException) {
                problem = R.string.photo_format_error
            } catch (_: SecurityException) {
                problem = R.string.photo_format_error
            } finally {
                camera?.delete()
                importing = false
            }
        }
    }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) import(uri)
    }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { saved ->
        val file = cameraId?.let { cameraFile(context, UUID.fromString(it)) }
        cameraId = null
        if (file != null) {
            if (saved) import(cameraUri(context, file), file) else file.delete()
        }
    }

    Text(stringResource(R.string.new_inspection), style = MaterialTheme.typography.titleLarge)
    Choice(stringResource(R.string.field_object), target?.let { targetLabel(it) }, targets, { targetLabel(it) }) {
        selected = it.id.toString()
    }
    Choice(stringResource(R.string.inspection_result), choice?.let { result(it) }, InspectionResult.entries, { result(it) }) {
        resultCode = it.wire
    }
    OutlinedTextField(timeText, { if (it.length <= 16) timeText = it }, Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.field_time, farm.zone.id)) }, singleLine = true, isError = time == null,
        supportingText = { Text(stringResource(if (time == null) R.string.field_time_error else R.string.field_time_format)) })
    OutlinedTextField(comment, { if (it.length <= 4000) comment = it }, Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.inspection_comment)) })
    Text(if (coordinates == null) stringResource(R.string.gps_empty) else stringResource(R.string.gps_value, coordinates.latitude, coordinates.longitude))
    OutlinedButton(enabled = !locating, onClick = {
        if (locationAllowed(context, Manifest.permission.ACCESS_FINE_LOCATION) ||
            locationAllowed(context, Manifest.permission.ACCESS_COARSE_LOCATION)) findLocation()
        else permission.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
    }) { Text(stringResource(if (locating) R.string.gps_loading else R.string.gps_capture)) }
    if (coordinates != null) TextButton(onClick = { latitude = null; longitude = null }, enabled = !locating) {
        Text(stringResource(R.string.gps_remove))
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(enabled = !importing && cameraId == null, onClick = {
            val id = UUID.randomUUID()
            val file = cameraFile(context, id)
            try {
                file.parentFile?.mkdirs()
                check(file.createNewFile())
                cameraId = id.toString()
                camera.launch(cameraUri(context, file))
            } catch (_: ActivityNotFoundException) {
                problem = R.string.camera_unavailable; cameraId = null; file.delete()
            } catch (_: IOException) {
                problem = R.string.error_storage; cameraId = null; file.delete()
            } catch (_: IllegalStateException) {
                problem = R.string.error_storage; cameraId = null; file.delete()
            }
        }) { Text(stringResource(R.string.camera_capture)) }
        OutlinedButton(enabled = !importing && cameraId == null, onClick = {
            gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
        }) { Text(stringResource(R.string.gallery_pick)) }
    }
    if (importing) LinearProgressIndicator(Modifier.fillMaxWidth())
    attachment?.let { photo ->
        Preview(photo.file, null)
        TextButton(enabled = !importing, onClick = { photo.file.delete(); attachment = null }) {
            Text(stringResource(R.string.photo_remove))
        }
    }
    problem?.let { Text(stringResource(it), color = MaterialTheme.colorScheme.error) }
    Button(enabled = target != null && choice != null && time != null && !importing && !locating && cameraId == null, onClick = {
        if (target != null && choice != null && time != null) {
            val draft = InspectionDraft(UUID.fromString(draftId), target, time, choice,
                comment.takeUnless { it.isBlank() }, coordinates, attachment)
            attachment = null // Тепер файлом володіє команда відправлення.
            submit(draft)
        }
    }) { Text(stringResource(R.string.field_submit)) }
}

@Composable private fun IssueForm(targets: List<FieldTarget>, submit: (IssueDraft) -> Unit) {
    val id = rememberSaveable { UUID.randomUUID().toString() }
    var selection by rememberSaveable { mutableStateOf("") }
    val target = targets.firstOrNull { it.id.toString() == selection }
    var title by rememberSaveable { mutableStateOf("") }
    var description by rememberSaveable { mutableStateOf("") }
    Text(stringResource(R.string.new_issue), style = MaterialTheme.typography.titleLarge)
    Choice(stringResource(R.string.field_object), target?.let { targetLabel(it) }, targets, { targetLabel(it) }) {
        selection = it.id.toString()
    }
    OutlinedTextField(title, { if (it.length <= 200) title = it }, Modifier.fillMaxWidth(), singleLine = true,
        label = { Text(stringResource(R.string.issue_title)) })
    OutlinedTextField(description, { if (it.length <= 8000) description = it }, Modifier.fillMaxWidth(),
        label = { Text(stringResource(R.string.issue_description)) })
    Button(enabled = target != null && title.isNotBlank(), onClick = {
        target?.let { submit(IssueDraft(UUID.fromString(id), it, utcNow(), title.trim(),
            description.takeUnless(String::isBlank), null)) }
    }) { Text(stringResource(R.string.field_submit)) }
}

@Composable private fun InspectionView(state: FieldState, zone: ZoneId, browser: FieldBrowser) {
    val details = state.inspection ?: return
    val row = details.record
    Text(state.name(row.water ?: row.pasture), style = MaterialTheme.typography.titleLarge)
    Text("${result(row.result)} · ${date(row.time, zone)} (${zone.id})")
    row.comment?.let { Text(it) }
    Text(row.coordinates?.let { stringResource(R.string.gps_value, it.latitude, it.longitude) } ?: stringResource(R.string.gps_empty))
    Text(stringResource(R.string.field_photos), style = MaterialTheme.typography.titleMedium)
    if (details.photos.isEmpty()) Text(stringResource(R.string.no_items))
    details.photos.forEachIndexed { index, photo ->
        if (photo.state == "ready") {
            OutlinedButton(onClick = { browser.photo(photo) }, enabled = !state.busy) {
                Text(stringResource(R.string.photo_open, index + 1))
            }
        } else Text(stringResource(R.string.photo_not_ready, index + 1))
    }
    state.viewer?.let { Preview(null, it) }
}

@Composable private fun IssueView(details: IssueDetails, state: FieldState, zone: ZoneId, browser: FieldBrowser) {
    val row = details.record
    Text(row.title, style = MaterialTheme.typography.titleLarge)
    Text("${state.name(row.target)} · ${date(row.time, zone)} (${zone.id}) · ${status(row.status)}")
    row.description?.let { Text(it) }
    var change by remember(row.id, row.version) { mutableStateOf<IssueStatus?>(null) }
    var note by remember(row.id, row.version) { mutableStateOf("") }
    if (state.error != null) {
        OutlinedButton(onClick = { browser.openIssue(row.id) }, enabled = !state.busy) {
            Text(stringResource(R.string.reload_issue))
        }
    } else {
        Choice(stringResource(R.string.change_status), change?.let { status(it) }, row.status.transitions(), { status(it) }) {
            change = it
        }
        if (change != null) {
            OutlinedTextField(note, { if (it.length <= 4000) note = it }, Modifier.fillMaxWidth(),
                label = { Text(stringResource(R.string.issue_note)) })
            Button(onClick = { change?.let { browser.changeStatus(row, it, note) } }, enabled = !state.busy) {
                Text(stringResource(R.string.field_submit))
            }
        }
    }
    Text(stringResource(R.string.issue_history), style = MaterialTheme.typography.titleMedium)
    details.events.forEach { event ->
        val eventTitle = when (event.kind) {
            "created" -> stringResource(R.string.issue_event_created)
            "commented" -> stringResource(R.string.issue_event_commented)
            else -> event.from?.let { "${status(it)} → ${status(event.to)}" } ?: status(event.to)
        }
        Text("${date(event.time, zone)} · $eventTitle")
        event.note?.let { Text(it) }
    }
}

@Composable private fun Preview(file: File?, bytes: ByteArray?) {
    val bitmap by produceState<android.graphics.Bitmap?>(null, file, bytes) {
        value = withContext(Dispatchers.IO) {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            fun decode(options: BitmapFactory.Options) = if (file != null) BitmapFactory.decodeFile(file.path, options)
                else bytes?.let { BitmapFactory.decodeByteArray(it, 0, it.size, options) }
            decode(bounds)
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0 ||
                bounds.outWidth.toLong() * bounds.outHeight > PHOTO_PIXELS) return@withContext null
            var sample = 1
            while (maxOf(bounds.outWidth, bounds.outHeight) / sample > 900) sample *= 2
            decode(BitmapFactory.Options().apply { inSampleSize = sample })
        }
    }
    bitmap?.let { Image(it.asImageBitmap(), stringResource(R.string.photo_preview), Modifier.fillMaxWidth().heightIn(max = 260.dp)) }
}

@Composable private fun <T> Choice(title: String, current: String?, values: List<T>, label: @Composable (T) -> String,
                                  select: (T) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Text(title, style = MaterialTheme.typography.labelLarge)
    Box {
        OutlinedButton(onClick = { expanded = true }, enabled = values.isNotEmpty(), modifier = Modifier.fillMaxWidth()) {
            Text(current ?: stringResource(R.string.field_choose))
        }
        DropdownMenu(expanded, { expanded = false }) {
            values.forEach { option ->
                DropdownMenuItem(text = { Text(label(option)) }, onClick = { expanded = false; select(option) })
            }
        }
    }
}

@Composable private fun FieldState.name(id: UUID) = targets.firstOrNull { it.id == id }?.name ?: stringResource(R.string.field_missing_object)
@Composable private fun targetLabel(target: FieldTarget): String {
    val kind = when (target.kind) {
        TargetKind.Pasture -> R.string.pasture
        TargetKind.Water -> R.string.water_point
        TargetKind.Station -> R.string.station_singular
    }
    return "${stringResource(kind)} · ${target.name}"
}
@Composable private fun result(value: InspectionResult) = stringResource(when (value) {
    InspectionResult.Ok -> R.string.result_ok
    InspectionResult.Attention -> R.string.result_attention
    InspectionResult.Unavailable -> R.string.result_unavailable
})
@Composable private fun status(value: IssueStatus) = stringResource(when (value) {
    IssueStatus.Open -> R.string.issue_open
    IssueStatus.InProgress -> R.string.issue_in_progress
    IssueStatus.Resolved -> R.string.issue_resolved
})
private fun date(instant: Instant, zone: ZoneId) = fieldTimeFormat.withZone(zone).format(instant)
private fun AuthException.fieldLabel() = when (status) {
    404 -> R.string.field_not_found
    409 -> R.string.field_conflict
    412, 428 -> R.string.field_version
    413 -> R.string.photo_size_error
    415 -> R.string.photo_format_error
    400, 422 -> R.string.field_invalid
    else -> problem.label()
}

