package com.gisa.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import com.gisa.app.BuildConfig
import com.gisa.app.Connection
import com.gisa.app.MainViewModel
import com.gisa.app.UiState
import com.gisa.app.protocol.Status
import com.gisa.app.protocol.Understood
import kotlin.math.roundToInt

@Composable
fun PairScreen(problems: List<String>, onScan: () -> Unit, onCode: (String, String) -> Unit) {
    var code by rememberSaveable { mutableStateOf("") }
    var simulator by rememberSaveable { mutableStateOf("") }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp), Arrangement.spacedBy(16.dp)) {
        Text("Pair with your sub", style = MaterialTheme.typography.headlineMedium)
        Text("Scan the QR code on the hull. This phone will then be able to command the sub.")
        Button(onScan, Modifier.fillMaxWidth()) { Text("Scan QR code") }
        OutlinedTextField(code, { code = it }, Modifier.fillMaxWidth(), label = { Text("Or type the pairing code") }, singleLine = true)
        if (BuildConfig.DEBUG)
            OutlinedTextField(simulator, { simulator = it }, Modifier.fillMaxWidth(), label = { Text("Simulator address (testing only)") }, singleLine = true)
        OutlinedButton({ onCode(code, simulator) }, Modifier.fillMaxWidth(), enabled = code.isNotBlank()) { Text("Pair with code") }
        Problems(problems)
    }
}

@Composable
private fun Problems(problems: List<String>) = problems.forEach {
    Text("• $it", color = MaterialTheme.colorScheme.error)
}

@Composable
fun MissionScreen(ui: UiState, model: MainViewModel, connect: () -> Unit) {
    val density = LocalDensity.current.density
    val map = remember { MapHandle(density) }
    var settingHome by rememberSaveable { mutableStateOf(false) }
    var mapMessage by remember { mutableStateOf<String?>(null) }
    val planning = !ui.away && ui.understood == null
    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), Arrangement.SpaceBetween, Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(ui.pairedName.orEmpty(), style = MaterialTheme.typography.titleMedium)
                Text(headline(ui), style = MaterialTheme.typography.bodySmall)
            }
            when {
                ui.connection == Connection.OFF && !ui.away -> {
                    TextButton(model::unpair) { Text("Unpair") }
                    Button(connect) { Text("Connect") }
                }
                else -> TextButton(model::disconnect) { Text(if (ui.connection == Connection.ON) "Disconnect" else "Stop") }
            }
        }
        Box(Modifier.weight(1f)) {
            MissionMap(ui, map, onTap = {
                if (planning) { if (settingHome) { model.setHome(it); settingHome = false } else model.addCorner(it) }
            }, Modifier.fillMaxSize())
        }
        Column(
            Modifier.fillMaxWidth().heightIn(max = 360.dp).verticalScroll(rememberScrollState()).padding(16.dp),
            Arrangement.spacedBy(8.dp),
        ) {
            Problems(ui.problems)
            val u = ui.understood
            when {
                ui.away -> Underway(ui, model)
                u != null -> Review(u, ui, model)
                else -> {
                    ui.status?.let { LastMission(it, ui, model) }
                    Text(if (settingHome) "Tap the map where the sub should return." else "Tap the map to mark the corners of the area to film.")
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(settingHome, { settingHome = !settingHome }, { Text("Set home") })
                        TextButton(model::undoCorner, enabled = ui.area.isNotEmpty()) { Text("Undo") }
                        TextButton(model::clearArea, enabled = ui.area.isNotEmpty()) { Text("Clear") }
                        TextButton({ map.saveOffline { mapMessage = it } }) { Text("Save map") }
                    }
                    mapMessage?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                    Setting("Depth", ui.depth, 0.5..8.0, 0.5, "m", model::setDepth)
                    Setting("Line spacing", ui.spacing, 1.0..20.0, 1.0, "m", model::setSpacing)
                    Setting("Time limit", ui.minutes.toDouble(), 5.0..180.0, 5.0, "min") { model.setMinutes(it.roundToInt()) }
                    Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                        Text("Lights"); Switch(ui.lights, model::setLights)
                    }
                }
            }
        }
        if (planning) Button(
            model::check, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
            enabled = ui.connection == Connection.ON && !ui.busy && ui.area.size >= 3 && ui.home != null,
        ) { Text("Send to sub for checking") }
    }
}

private fun headline(ui: UiState): String {
    val s = ui.status
    return when (ui.connection) {
        Connection.CONNECTING -> if (ui.away) "Out of contact. Waiting for it to surface" else "Looking for the sub"
        Connection.OFF -> if (ui.away) "Out of contact. Waiting for it to surface" else "Not connected"
        Connection.ON -> listOfNotNull("Connected", s?.battery?.let { "battery $it%" }, if (s?.leak == true) "LEAK" else null).joinToString(", ")
    }
}

@Composable
private fun Setting(name: String, value: Double, range: ClosedRange<Double>, step: Double, unit: String, set: (Double) -> Unit) {
    val shown = if (value % 1 == 0.0) value.toInt().toString() else value.toString()
    Column {
        Text("$name: $shown $unit")
        Slider(
            value.toFloat(), { set((it / step).roundToInt() * step) },
            valueRange = range.start.toFloat()..range.endInclusive.toFloat(),
        )
    }
}

@Composable
private fun Review(u: Understood, ui: UiState, model: MainViewModel) {
    Text("The sub understood this mission", style = MaterialTheme.typography.titleMedium)
    Text("${u.dives} dives at up to ${u.depth} m, ${u.distance} m of travel")
    Text("About ${(u.seconds + 59) / 60} minutes, ${u.battery}% battery, ${u.videoMb} MB of video")
    Text("Check that the yellow surface path and the way home are clear of land and boats. Once it dives, you cannot call it back.")
    Button(model::launch, Modifier.fillMaxWidth(), enabled = !ui.busy) { Text("Launch") }
    OutlinedButton(model::discard, Modifier.fillMaxWidth(), enabled = !ui.busy) { Text("Change mission") }
}

@Composable
private fun Underway(ui: UiState, model: MainViewModel) {
    val s = ui.status
    val on = ui.connection == Connection.ON
    if (s?.state == "COUNTDOWN" && on) {
        Text("Leaving in ${s.countdown} s", style = MaterialTheme.typography.headlineSmall)
        Button(model::cancelCountdown, Modifier.fillMaxWidth(), enabled = !ui.busy) { Text("Cancel launch") }
        return
    }
    Text(if (on && s != null) describe(s) else "The sub is on its own", style = MaterialTheme.typography.titleMedium)
    if (on) {
        s?.reason?.let { Text(it) }
        Button(
            model::abort, Modifier.fillMaxWidth(), enabled = !ui.busy && s?.outcome == null,
            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
        ) { Text("Abort and return home") }
    } else {
        Text("Keep this phone near the water. It reconnects when the sub surfaces close enough.")
    }
}

private fun describe(s: Status) = when (s.state) {
    "SURFACE_FIX" -> "At the surface, dive ${s.dive} of ${s.dives} is next"
    "RETURN_HOME" -> "Returning home"
    "ABORT" -> "Mission stopped, surfacing"
    else -> "Diving"
}

@Composable
private fun LastMission(s: Status, ui: UiState, model: MainViewModel) {
    if (s.outcome != null) {
        Text(if (s.outcome == "completed") "Mission completed" else "Mission ended early", style = MaterialTheme.typography.titleMedium)
        s.reason?.let { Text(it) }
    }
    if (ui.connection == Connection.ON)
        OutlinedButton(model::downloadFootage, Modifier.fillMaxWidth(), enabled = !ui.busy) { Text("Download footage") }
    ui.download?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
}
