package com.gisa.app.ui

import android.graphics.Color
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.gisa.app.UiState
import com.gisa.app.protocol.Point
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.offline.OfflineManager
import org.maplibre.android.offline.OfflineRegion
import org.maplibre.android.offline.OfflineRegionError
import org.maplibre.android.offline.OfflineRegionStatus
import org.maplibre.android.offline.OfflineTilePyramidRegionDefinition
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.PropertyFactory.circleColor
import org.maplibre.android.style.layers.PropertyFactory.circleRadius
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeColor
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeWidth
import org.maplibre.android.style.layers.PropertyFactory.lineColor
import org.maplibre.android.style.layers.PropertyFactory.lineWidth
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.LineString
import org.maplibre.geojson.Point as GeoPoint

private const val STYLE = "https://tiles.openfreemap.org/styles/liberty"
private const val BLANK = """{"version":8,"sources":{},"layers":[{"id":"bg","type":"background","paint":{"background-color":"#CFE3EC"}}]}"""

class MapHandle(private val density: Float) {
    internal var map: MapLibreMap? = null
    val center get() = map?.cameraPosition?.target?.let { Point(it.latitude, it.longitude) }

    fun saveOffline(report: (String) -> Unit) {
        val m = map ?: return
        val zoom = m.cameraPosition.zoom
        if (zoom < 12) return report("Zoom in to the lake before saving the map")
        val area = OfflineTilePyramidRegionDefinition(STYLE, m.projection.visibleRegion.latLngBounds, zoom - 1, 16.0.coerceAtLeast(zoom), density)
        OfflineManager.getInstance(context!!).createOfflineRegion(area, "lake".toByteArray(), object : OfflineManager.CreateOfflineRegionCallback {
            override fun onError(error: String) = report("Could not save the map: $error")
            override fun onCreate(offlineRegion: OfflineRegion) {
                offlineRegion.setObserver(object : OfflineRegion.OfflineRegionObserver {
                    override fun onStatusChanged(status: OfflineRegionStatus) =
                        report(if (status.isComplete) "Map saved for offline use" else "Saving map: ${status.completedResourceCount} parts")
                    override fun onError(error: OfflineRegionError) = report("Map problem: ${error.message}")
                    override fun mapboxTileCountLimitExceeded(limit: Long) = report("Too large to save. Zoom in.")
                })
                offlineRegion.setDownloadState(OfflineRegion.STATE_ACTIVE)
            }
        })
    }

    internal var context: android.content.Context? = null
}

@Composable
fun MissionMap(ui: UiState, handle: MapHandle, onTap: (Point) -> Unit, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val tap by rememberUpdatedState(onTap)
    var style by remember { mutableStateOf<Style?>(null) }
    val view = remember {
        MapLibre.getInstance(context)
        MapView(context).apply {
            onCreate(null)
            getMapAsync { map ->
                handle.map = map
                handle.context = context.applicationContext
                map.addOnMapClickListener { tap(Point(it.latitude, it.longitude)); true }
                fun ready(s: Style) { addLayers(s); style = s }
                // Without internet or a saved map, planning still works on a blank background.
                addOnDidFailLoadingMapListener { if (style == null) map.setStyle(Style.Builder().fromJson(BLANK), ::ready) }
                map.setStyle(Style.Builder().fromUri(STYLE), ::ready)
            }
        }
    }
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> view.onStart()
                Lifecycle.Event.ON_RESUME -> view.onResume()
                Lifecycle.Event.ON_PAUSE -> view.onPause()
                Lifecycle.Event.ON_STOP -> view.onStop()
                else -> Unit
            }
        }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer); handle.map = null; view.onStop(); view.onDestroy() }
    }
    AndroidView({ view }, modifier)

    val position = ui.status?.position
    LaunchedEffect(style, position != null) {
        if (style != null && position != null)
            handle.map?.animateCamera(CameraUpdateFactory.newLatLngZoom(LatLng(position.lat, position.lon), 17.0))
    }
    LaunchedEffect(style, ui.area, ui.home, ui.understood, position) {
        style?.getSourceAs<GeoJsonSource>("mission")?.setGeoJson(FeatureCollection.fromFeatures(features(ui)))
    }
}

private fun geo(p: Point) = GeoPoint.fromLngLat(p.lon, p.lat)

private fun features(ui: UiState): List<Feature> = buildList {
    fun line(points: List<Point>, kind: String) {
        if (points.size > 1) add(Feature.fromGeometry(LineString.fromLngLats(points.map(::geo))).apply { addStringProperty("kind", kind) })
    }
    fun dot(p: Point, kind: String) = add(Feature.fromGeometry(geo(p)).apply { addStringProperty("kind", kind) })
    line(if (ui.area.size > 2) ui.area + ui.area.first() else ui.area, "area")
    ui.understood?.route?.let { dives ->
        dives.forEach { line(it, "dive") }
        // Surface travel, including the way home: this must be free of obstacles.
        val stops = listOfNotNull(ui.status?.position ?: ui.home)
        (stops + dives.flatMap { listOf(it.first(), it.last()) } + listOfNotNull(ui.home)).chunked(2).forEach { line(it, "surface") }
    }
    ui.area.forEach { dot(it, "corner") }
    ui.home?.let { dot(it, "home") }
    ui.status?.position?.let { dot(it, "sub") }
}

private fun addLayers(style: Style) {
    style.addSource(GeoJsonSource("mission"))
    val kind = Expression.get("kind")
    fun pick(vararg colors: Pair<String, Int>) = Expression.match(
        kind, Expression.color(Color.TRANSPARENT), *colors.map { (k, c) -> Expression.stop(k, Expression.color(c)) }.toTypedArray(),
    )
    style.addLayer(LineLayer("lines", "mission").withProperties(
        lineWidth(3f),
        lineColor(pick("area" to 0xFF0B4F6C.toInt(), "dive" to 0xFFD1495B.toInt(), "surface" to 0xFFEDAE49.toInt())),
    ).withFilter(Expression.eq(Expression.geometryType(), "LineString")))
    style.addLayer(CircleLayer("dots", "mission").withProperties(
        circleRadius(7f), circleStrokeWidth(2f), circleStrokeColor(Color.WHITE),
        circleColor(pick("corner" to 0xFF0B4F6C.toInt(), "home" to 0xFF2E7D32.toInt(), "sub" to 0xFFF4B400.toInt())),
    ).withFilter(Expression.eq(Expression.geometryType(), "Point")))
}
