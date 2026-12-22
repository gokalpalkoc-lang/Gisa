package com.gisa.app.protocol

import org.json.JSONArray
import org.json.JSONObject

data class Point(val lat: Double, val lon: Double)

data class Mission(
    val id: String, val area: List<Point>, val home: Point, val depth: Double, val spacing: Double,
    val minutes: Int, val lights: Boolean,
) {
    fun toJson(): String {
        fun json(p: Point) = JSONObject().put("lat", p.lat).put("lon", p.lon)
        return JSONObject()
            .put("version", 1).put("mission_id", id)
            .put("area", JSONArray(area.map(::json))).put("home", json(home))
            .put("depth_m", depth).put("leg_spacing_m", spacing).put("max_duration_s", minutes * 60)
            .put("camera", JSONObject().put("resolution", "1080p").put("fps", 30).put("lights", lights))
            .toString()
    }
}

/** The sub's own description of the mission it accepted. */
data class Understood(
    val missionId: String, val plan: String, val route: List<List<Point>>, val depth: Double, val dives: Int,
    val distance: Int, val seconds: Int, val battery: Double, val videoMb: Int,
) {
    companion object {
        fun parse(o: JSONObject) = Understood(
            o.getString("mission_id"), o.getString("plan"),
            o.getJSONArray("route").items<JSONArray>().map { dive -> dive.items<JSONArray>().map(::point) },
            o.getDouble("depth_m"), o.getInt("dives"), o.getInt("distance_m"), o.getInt("duration_s"),
            o.getDouble("battery_pct"), o.getInt("video_mb"),
        )
    }
}

data class Status(
    val state: String, val dive: Int, val dives: Int, val countdown: Int, val outcome: String?, val reason: String?,
    val battery: Int?, val depth: Double?, val leak: Boolean, val position: Point?,
) {
    val atRest get() = state in setOf("IDLE", "VALIDATED", "RECOVERY")

    companion object {
        fun parse(o: JSONObject) = Status(
            o.getString("state"), o.optInt("dive"), o.optInt("dives"), o.optInt("countdown_s"),
            o.text("outcome"), o.text("reason"),
            if (o.has("battery_pct")) o.getInt("battery_pct") else null,
            if (o.isNull("depth_m")) null else o.getDouble("depth_m"),
            o.optBoolean("leak"), o.optJSONArray("pos")?.let(::point),
        )
    }
}

data class Footage(val ssid: String?, val url: String?, val port: Int) {
    companion object {
        fun parse(o: JSONObject) = Footage(o.text("ssid"), o.text("url"), o.getInt("port"))
    }
}

/** Contents of the QR code on the hull: gisa1:name:key */
data class Pairing(val name: String, val key: ByteArray, val text: String) {
    companion object {
        fun parse(text: String): Pairing? {
            val match = Regex("gisa1:([^:]{1,32}):([0-9a-f]{64})").matchEntire(text.trim()) ?: return null
            val (name, hex) = match.destructured
            return Pairing(name, hex.chunked(2).map { it.toInt(16).toByte() }.toByteArray(), match.value)
        }
    }
}

private fun point(a: JSONArray) = Point(a.getDouble(0), a.getDouble(1))
private fun JSONObject.text(name: String) = if (isNull(name)) null else getString(name)

@Suppress("UNCHECKED_CAST")
private fun <T> JSONArray.items(): List<T> = List(length()) { get(it) as T }
