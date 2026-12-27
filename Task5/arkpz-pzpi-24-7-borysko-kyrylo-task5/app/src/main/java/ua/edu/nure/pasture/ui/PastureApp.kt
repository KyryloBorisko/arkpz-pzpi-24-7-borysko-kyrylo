package ua.edu.nure.pasture.ui

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.*
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ua.edu.nure.pasture.BuildConfig
import ua.edu.nure.pasture.R
import ua.edu.nure.pasture.network.AuthProblem

private val colors = lightColorScheme(
    primary = Color(0xFF285943), onPrimary = Color.White,
    surface = Color.White, background = Color(0xFFF7F8F5),
    onSurface = Color(0xFF202923), onBackground = Color(0xFF202923),
    secondaryContainer = Color(0xFFE7F0E9), onSecondaryContainer = Color(0xFF204533),
    outline = Color(0xFF6D7B71),
)

private enum class Page(val title: Int, val icon: ImageVector, val data: FarmPage? = null) {
    Overview(R.string.overview, Icons.Default.Home, FarmPage.Overview),
    Stations(R.string.stations, Icons.Default.Place, FarmPage.Stations),
    Inspections(R.string.inspections, Icons.AutoMirrored.Filled.List, FarmPage.Inspections),
    Sync(R.string.sync, Icons.Default.Refresh),
    Settings(R.string.settings, Icons.Default.Settings),
}

@Composable
fun PastureApp(model: AuthViewModel) {
    val state by model.state.collectAsStateWithLifecycle()
    val farms by model.farmBrowser.state.collectAsStateWithLifecycle()
    val field by model.fieldBrowser.state.collectAsStateWithLifecycle()
    val online by model.online.collectAsStateWithLifecycle()
    val sync by model.syncState.collectAsStateWithLifecycle()
    var inspectionSection by rememberSaveable(state.account) { mutableIntStateOf(0) }
    var bleOpen by remember(state.account) { mutableStateOf(false) }
    var selected by remember(state.account) { mutableStateOf(Page.Overview) }
    MaterialTheme(colorScheme = colors) {
        Scaffold(containerColor = colors.background, bottomBar = {
            if (state.account != null) NavigationBar(containerColor = colors.surface) {
                Page.entries.forEach { page ->
                    NavigationBarItem(
                        selected = selected == page,
                        enabled = !state.busy,
                        onClick = { page.data?.let(model.farmBrowser::show); if (page != selected) bleOpen = false; selected = page },
                        icon = { Icon(page.icon, contentDescription = stringResource(page.title)) },
                        label = {
                            val label = when (page) {
                                Page.Sync -> R.string.sync_compact
                                Page.Settings -> R.string.settings_compact
                                else -> page.title
                            }
                            Text(stringResource(label), maxLines = 2, textAlign = TextAlign.Center,
                                style = MaterialTheme.typography.labelSmall)
                        },
                        alwaysShowLabel = false,
                    )
                }
            }
        }) { padding ->
            Column(
                Modifier.fillMaxSize().padding(padding).imePadding()
                    .verticalScroll(key(selected, farms.farm?.id, farms.station, farms.plan) { rememberScrollState() }).padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Column(Modifier.widthIn(max = 560.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Text(stringResource(R.string.app_name), color = colors.primary, style = MaterialTheme.typography.titleLarge)
                    if (state.account != null && (!online || sync.cached || sync.authRequired)) {
                        Text(stringResource(if (sync.authRequired) R.string.sync_auth else R.string.cached_data),
                            color = colors.primary)
                    }
                    if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                    state.problem?.let { Text(stringResource(it.label()), color = colors.error) }
                    when {
                        state.account == null -> {
                            LoginForm(state, model::login)
                            ServerForm(state, model::saveAddress)
                        }
                        selected == Page.Settings -> {
                            Text(stringResource(selected.title), style = MaterialTheme.typography.headlineSmall)
                            ServerForm(state, model::saveAddress)
                            OutlinedButton(onClick = model::logout, enabled = !state.busy) { Text(stringResource(R.string.logout)) }
                        }
                        else -> {
                            Text(stringResource(selected.title), style = MaterialTheme.typography.headlineSmall)
                            when (selected) {
                                Page.Sync -> SyncScreen(online, sync, farms.farms, model::syncNow, model::logout)
                                Page.Overview -> {
                                    Text(stringResource(R.string.account, state.account.orEmpty()))
                                    FarmScreen(farms, model.farmBrowser)
                                }
                                Page.Inspections -> {
                                    ScrollableTabRow(selectedTabIndex = inspectionSection, edgePadding = 0.dp) {
                                        listOf(R.string.field_plans, R.string.completed_inspections, R.string.issues).forEachIndexed { index, label ->
                                            Tab(selected = inspectionSection == index, onClick = { inspectionSection = index },
                                                text = { Text(stringResource(label)) })
                                        }
                                    }
                                    if (inspectionSection == 0) FarmScreen(farms, model.farmBrowser)
                                    else FarmScreen(farms, model.farmBrowser) { farm ->
                                        key(farm.id, inspectionSection) {
                                            val waiting = sync.queue.count { it.farm == farm.id.toString() && it.state != "conflict" }
                                            if (waiting > 0) Text(stringResource(R.string.sync_waiting, waiting))
                                            FieldScreen(farm, if (inspectionSection == 1) FieldPage.Inspections else FieldPage.Issues,
                                                field, model.fieldBrowser)
                                        }
                                    }
                                }
                                Page.Stations -> {
                                    if (farms.farm != null) {
                                        OutlinedButton(onClick = { bleOpen = !bleOpen }) {
                                            Text(stringResource(if (bleOpen) R.string.back_list else R.string.ble_title))
                                        }
                                    }
                                    if (bleOpen) FarmScreen(farms, model.farmBrowser) { farm ->
                                        key(farm.id) { BleScreen(farm, model, sync) }
                                    }
                                    else FarmScreen(farms, model.farmBrowser)
                                }
                                else -> FarmScreen(farms, model.farmBrowser)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun LoginForm(state: AuthState, submit: (String, String) -> Unit) {
    var username by rememberSaveable { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    Card(colors = CardDefaults.cardColors(containerColor = colors.surface)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.login_title), style = MaterialTheme.typography.headlineSmall)
            OutlinedTextField(username, { username = it }, Modifier.fillMaxWidth(), enabled = !state.busy,
                label = { Text(stringResource(R.string.username)) }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
            OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(), enabled = !state.busy,
                label = { Text(stringResource(R.string.password)) }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                visualTransformation = PasswordVisualTransformation())
            Button(
                onClick = { submit(username, password); password = "" },
                enabled = !state.busy && state.origin.isNotEmpty() && username.isNotBlank() && password.isNotEmpty(),
                modifier = Modifier.fillMaxWidth(),
            ) { Text(stringResource(R.string.login)) }
        }
    }
}

@Composable
private fun ServerForm(state: AuthState, save: (String) -> Unit) {
    var address by rememberSaveable(state.origin) { mutableStateOf(state.origin) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedTextField(address, { address = it }, Modifier.fillMaxWidth(), enabled = !state.busy,
            label = { Text(stringResource(R.string.server)) }, singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
            supportingText = { Text(stringResource(if (BuildConfig.DEBUG) R.string.server_debug else R.string.server_release)) })
        OutlinedButton(onClick = { save(address) }, enabled = !state.busy && address.isNotBlank() && address != state.origin) {
            Text(stringResource(R.string.save_server))
        }
    }
}

internal fun AuthProblem.label() = when (this) {
    AuthProblem.ADDRESS -> R.string.error_address
    AuthProblem.CREDENTIALS -> R.string.error_credentials
    AuthProblem.UNAUTHORIZED -> R.string.error_session
    AuthProblem.FORBIDDEN -> R.string.error_forbidden
    AuthProblem.NETWORK -> R.string.error_network
    AuthProblem.SERVER -> R.string.error_server
    AuthProblem.RESPONSE -> R.string.error_response
    AuthProblem.STORAGE -> R.string.error_storage
}
