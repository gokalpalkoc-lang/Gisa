package com.gisa.app

import android.app.Application
import android.content.Context
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.gisa.app.link.BleLink
import com.gisa.app.link.FootageClient
import com.gisa.app.link.SubClient
import com.gisa.app.link.TcpLink
import com.gisa.app.protocol.Footage
import com.gisa.app.protocol.Mission
import com.gisa.app.protocol.Pairing
import com.gisa.app.protocol.Point
import com.gisa.app.protocol.Status
import com.gisa.app.protocol.Understood
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.UUID

enum class Connection { OFF, CONNECTING, ON }

data class UiState(
    val pairedName: String? = null,
    val connection: Connection = Connection.OFF,
    val status: Status? = null,
    val area: List<Point> = emptyList(),
    val home: Point? = null,
    val depth: Double = 2.0,
    val spacing: Double = 4.0,
    val minutes: Int = 30,
    val lights: Boolean = true,
    val understood: Understood? = null,
    val away: Boolean = false, // launched and out of contact
    val busy: Boolean = false,
    val problems: List<String> = emptyList(),
    val download: String? = null,
)

class MainViewModel(app: Application) : AndroidViewModel(app) {
    private val store = app.getSharedPreferences("pairing", Context.MODE_PRIVATE)
    private val _ui = MutableStateFlow(UiState())
    val ui = _ui.asStateFlow()
    private var pairing: Pairing? = null
    private var client: SubClient? = null
    private var connecting: Job? = null

    /** Set in debug builds to use the simulator instead of Bluetooth. */
    private val simulator: String? get() = store.getString("simulator", null)?.takeIf { BuildConfig.DEBUG && it.isNotBlank() }
    val needsBluetooth get() = simulator == null

    init { store.getString("code", null)?.let(Pairing::parse)?.let(::use) }

    private fun use(p: Pairing) { pairing = p; _ui.update { it.copy(pairedName = p.name, problems = emptyList()) } }

    fun pair(code: String, simulatorAddress: String = "") {
        val p = Pairing.parse(code) ?: return fail("That is not a Gisa pairing code")
        store.edit().putString("code", p.text).putString("simulator", simulatorAddress.trim()).apply()
        use(p)
    }

    fun unpair() {
        disconnect()
        store.edit().clear().apply()
        pairing = null
        _ui.value = UiState()
    }

    // ---- connection ----

    fun connect() {
        val p = pairing ?: return
        if (connecting?.isActive == true) return
        connecting = viewModelScope.launch {
            // While the sub is away, keep looking for it until it surfaces.
            do {
                _ui.update { it.copy(connection = Connection.CONNECTING, problems = emptyList()) }
                try { talk(p) } catch (e: CancellationException) { throw e } catch (e: Exception) {
                    if (!_ui.value.away) fail(e.message ?: "Connection failed")
                } finally {
                    client?.close()
                    client = null
                    // The sub forgets an unlaunched mission when the link drops, so the app does too.
                    _ui.update { it.copy(connection = Connection.OFF, understood = null, busy = false) }
                }
                if (_ui.value.away) delay(3000)
            } while (_ui.value.away)
        }
    }

    private suspend fun talk(p: Pairing) {
        val address = simulator
        val link = if (address == null) BleLink.open(getApplication(), p.name) else
            TcpLink.open(address.substringBeforeLast(':'), address.substringAfterLast(':').toInt())
        val c = SubClient(link, p.key)
        client = c
        val welcome = c.connect()
        show(Status.parse(welcome.getJSONObject("status")))
        _ui.update { it.copy(connection = Connection.ON) }
        while (true) {
            delay(1000)
            show(Status.parse(c.ask("status").body))
        }
    }

    private fun show(s: Status) = _ui.update {
        it.copy(status = s, away = !s.atRest, home = it.home ?: s.position,
            understood = if (s.state == "VALIDATED") it.understood else null)
    }

    fun disconnect() {
        _ui.update { it.copy(away = false) }
        connecting?.cancel()
    }

    // ---- mission ----

    fun addCorner(p: Point) = edit { if (it.area.size < 20) it.copy(area = it.area + p) else it }
    fun undoCorner() = edit { it.copy(area = it.area.dropLast(1)) }
    fun clearArea() = edit { it.copy(area = emptyList()) }
    fun setHome(p: Point) = edit { it.copy(home = p) }
    fun setDepth(v: Double) = edit { it.copy(depth = v) }
    fun setSpacing(v: Double) = edit { it.copy(spacing = v) }
    fun setMinutes(v: Int) = edit { it.copy(minutes = v) }
    fun setLights(v: Boolean) = edit { it.copy(lights = v) }

    /** Any edit makes the sub's earlier answer out of date. */
    private fun edit(change: (UiState) -> UiState) {
        if (_ui.value.understood != null) discard()
        _ui.update { change(it).copy(problems = emptyList()) }
    }

    fun check() = request { c ->
        val s = _ui.value
        val mission = Mission(UUID.randomUUID().toString(), s.area, s.home!!, s.depth, s.spacing, s.minutes, s.lights)
        val reply = c.ask("mission", mission.toJson())
        when (reply.type) {
            "understood" -> {
                val u = Understood.parse(reply.body)
                if (u.missionId == mission.id) _ui.update { it.copy(understood = u) } else fail("The sub answered about another mission")
            }
            else -> showProblems(reply.body)
        }
    }

    fun launch() = request { c ->
        val u = _ui.value.understood ?: return@request
        val reply = c.ask("launch", JSONObject().put("mission_id", u.missionId).put("plan", u.plan).toString())
        if (reply.type == "launch_ack") _ui.update { it.copy(understood = null, away = true) } else showProblems(reply.body)
    }

    fun discard() { _ui.update { it.copy(understood = null) }; request { it.ask("cancel") } }

    fun cancelCountdown() = request { c ->
        if (!c.ask("cancel").body.optBoolean("ok")) fail("Too late to cancel. Use Abort if the sub is still at the surface.")
    }

    fun abort() = request { c ->
        if (!c.ask("abort").body.optBoolean("ok")) fail("There is no mission to abort")
    }

    // ---- footage ----

    fun downloadFootage() = request { c ->
        val reply = c.ask("footage")
        if (reply.type != "footage") return@request showProblems(reply.body)
        val footage = Footage.parse(reply.body)
        val key = pairing!!.key
        viewModelScope.launch {
            _ui.update { it.copy(download = "Joining the sub's Wi-Fi") }
            var files: FootageClient? = null
            try {
                files = FootageClient(getApplication(), key, FootageClient.address(footage, simulator?.substringBeforeLast(':')))
                footage.ssid?.let { files.join(it) }
                val list = files.list()
                list.forEachIndexed { i, f ->
                    _ui.update { it.copy(download = "Downloading ${i + 1} of ${list.size}") }
                    files.download(f)
                }
                _ui.update { it.copy(download = if (list.isEmpty()) "No footage on the sub" else "Saved ${list.size} files to Downloads/Gisa") }
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                _ui.update { it.copy(download = "Download stopped: ${e.message}. Try again to continue.") }
            } finally { files?.leave() }
        }
    }

    private fun request(action: suspend (SubClient) -> Unit) {
        val c = client ?: return fail("Not connected")
        viewModelScope.launch {
            _ui.update { it.copy(busy = true, problems = emptyList()) }
            try { action(c) } catch (e: CancellationException) { throw e } catch (e: Exception) {
                if (!c.departed) fail(e.message ?: "Request failed")
            } finally { _ui.update { it.copy(busy = false) } }
        }
    }

    private fun showProblems(body: JSONObject) {
        val list = body.optJSONArray("problems")
        _ui.update { s ->
            s.copy(problems = if (list == null) listOf(body.optString("message", "Request refused")) else List(list.length(), list::getString))
        }
    }

    fun fail(message: String) { _ui.update { it.copy(problems = listOf(message)) } }

    override fun onCleared() { client?.close() }
}
