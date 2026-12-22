package com.gisa.app.link

import android.content.ContentValues
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.Uri
import android.net.wifi.WifiNetworkSpecifier
import android.os.Environment
import android.provider.MediaStore
import com.gisa.app.protocol.Footage
import com.gisa.app.protocol.Wire
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

data class RemoteFile(val path: String, val size: Long)

/** Joins the sub's hotspot and copies footage into Downloads/Gisa. */
class FootageClient(private val context: Context, private val key: ByteArray, private val base: String) {
    private val connectivity = context.getSystemService(ConnectivityManager::class.java)
    private var network: Network? = null
    private var callback: ConnectivityManager.NetworkCallback? = null

    suspend fun join(ssid: String) = suspendCancellableCoroutine { cont ->
        val specifier = WifiNetworkSpecifier.Builder().setSsid(ssid).setWpa2Passphrase(Wire.derive(key, "wifi")).build()
        val request = NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).setNetworkSpecifier(specifier).build()
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(n: Network) { network = n; if (cont.isActive) cont.resume(Unit) }
            override fun onUnavailable() {
                if (cont.isActive) cont.resumeWithException(IOException("Could not join the sub's Wi-Fi"))
            }
        }
        callback = cb
        connectivity.requestNetwork(request, cb, 60_000)
        cont.invokeOnCancellation { leave() }
    }

    fun leave() {
        callback?.let { runCatching { connectivity.unregisterNetworkCallback(it) } }
        callback = null
        network = null
    }

    private fun connect(path: String): HttpURLConnection {
        val url = URL("$base$path")
        val c = (network?.openConnection(url) ?: url.openConnection()) as HttpURLConnection
        c.connectTimeout = 8000
        c.readTimeout = 15_000
        c.setRequestProperty("Authorization", "Bearer ${Wire.derive(key, "http")}")
        c.setRequestProperty("Accept-Encoding", "identity")
        return c
    }

    suspend fun list(): List<RemoteFile> = withContext(Dispatchers.IO) {
        val a = JSONArray(connect("/files").inputStream.bufferedReader().use { it.readText() })
        List(a.length()) { a.getJSONObject(it).run { RemoteFile(getString("path"), getLong("size")) } }
            .filterNot { it.path.substringAfterLast('/').startsWith(".") }
    }

    /** Skips files already saved; an interrupted file continues where it stopped. */
    suspend fun download(file: RemoteFile) = withContext(Dispatchers.IO) {
        val parts = Uri.decode(file.path).split('/')
        val name = parts.last()
        val folder = "${Environment.DIRECTORY_DOWNLOADS}/Gisa/${parts.dropLast(1).joinToString("_")}/"
        if (saved(folder, name, file.size)) return@withContext
        val partial = File(context.cacheDir, "download-" + file.path.hashCode().toString(16) + "-" + file.size)
        if (partial.length() < file.size) {
            val c = connect("/files/${file.path}")
            if (partial.length() > 0) c.setRequestProperty("Range", "bytes=${partial.length()}-")
            val resumed = c.responseCode == 206
            if (!resumed && c.responseCode != 200) throw IOException("Download failed (${c.responseCode})")
            c.inputStream.use { input ->
                java.io.FileOutputStream(partial, resumed).use { out ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        ensureActive()
                        val n = input.read(buffer)
                        if (n < 0) break
                        out.write(buffer, 0, n)
                    }
                }
            }
        }
        if (partial.length() != file.size) { partial.delete(); throw IOException("$name arrived incomplete") }
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, name)
            put(MediaStore.Downloads.RELATIVE_PATH, folder)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("Can't save files")
        try {
            resolver.openOutputStream(uri)!!.use { out -> partial.inputStream().use { it.copyTo(out) } }
            resolver.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        } catch (e: Throwable) { resolver.delete(uri, null, null); throw e }
        partial.delete()
        Unit
    }

    private fun saved(folder: String, name: String, size: Long): Boolean = context.contentResolver.query(
        MediaStore.Downloads.EXTERNAL_CONTENT_URI, arrayOf(MediaStore.Downloads._ID),
        "${MediaStore.Downloads.RELATIVE_PATH}=? AND ${MediaStore.Downloads.DISPLAY_NAME}=? AND ${MediaStore.Downloads.SIZE}=?",
        arrayOf(folder, name, size.toString()), null,
    )?.use { it.count > 0 } ?: false

    companion object {
        fun address(footage: Footage, fallbackHost: String?) =
            footage.url ?: "http://${fallbackHost ?: throw IOException("The sub gave no address")}:${footage.port}"
    }
}
