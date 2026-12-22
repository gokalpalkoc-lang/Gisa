package com.gisa.app.link

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.ParcelUuid
import com.gisa.app.protocol.Wire
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.io.IOException
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

private val SERVICE: UUID = UUID.fromString("6a1f0001-7b1c-4d53-9c52-6769736130a1")
private val TO_SUB: UUID = UUID.fromString("6a1f0002-7b1c-4d53-9c52-6769736130a1")
private val TO_APP: UUID = UUID.fromString("6a1f0003-7b1c-4d53-9c52-6769736130a1")
private val NOTIFY_SETTING: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

/** Callers must hold the Bluetooth permissions. Android allows one GATT operation at a time. */
@SuppressLint("MissingPermission")
class BleLink private constructor() : Link {
    override val packets = Channel<ByteArray>(Channel.UNLIMITED)
    private val done = Channel<Int>(Channel.UNLIMITED) // status of each finished operation
    private lateinit var gatt: BluetoothGatt
    private lateinit var toSub: BluetoothGattCharacteristic
    @Volatile private var mtu = 23

    private val callback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, state: Int) {
            if (state == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                done.trySend(status)
            } else {
                done.close()
                packets.close()
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, value: Int, status: Int) { mtu = value; done.trySend(status) }
        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) { done.trySend(status) }
        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, status: Int) { done.trySend(status) }
        override fun onCharacteristicWrite(g: BluetoothGatt, c: BluetoothGattCharacteristic, status: Int) { done.trySend(status) }

        @Deprecated("Used before Android 13")
        @Suppress("DEPRECATION")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            if (Build.VERSION.SDK_INT < 33) packets.trySend(c.value.copyOf())
        }

        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) {
            packets.trySend(value)
        }
    }

    private suspend fun finish(what: String, started: Boolean = true) {
        val status = if (started) withTimeoutOrNull(8000) { done.receiveCatching().getOrNull() } else null
        if (status != BluetoothGatt.GATT_SUCCESS) throw IOException("Bluetooth: $what failed")
    }

    private suspend fun open(context: Context, device: BluetoothDevice) {
        gatt = device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
            ?: throw IOException("Bluetooth is off")
        finish("connecting")
        finish("setup", gatt.requestMtu(517))
        if (mtu - 3 < Wire.PACKET) throw IOException("This phone's Bluetooth packets are too small ($mtu)")
        finish("finding services", gatt.discoverServices())
        val service = gatt.getService(SERVICE) ?: throw IOException("This device is not a Gisa sub")
        toSub = service.getCharacteristic(TO_SUB)
        val toApp = service.getCharacteristic(TO_APP)
        gatt.setCharacteristicNotification(toApp, true)
        val setting = toApp.getDescriptor(NOTIFY_SETTING)
        val on = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
        val started = if (Build.VERSION.SDK_INT >= 33) gatt.writeDescriptor(setting, on) == 0 else {
            @Suppress("DEPRECATION") run { setting.value = on; gatt.writeDescriptor(setting) }
        }
        finish("subscribing", started)
    }

    override suspend fun send(packet: ByteArray) {
        val type = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT // each packet is acknowledged
        val started = if (Build.VERSION.SDK_INT >= 33) gatt.writeCharacteristic(toSub, packet, type) == 0 else {
            @Suppress("DEPRECATION") run { toSub.writeType = type; toSub.value = packet; gatt.writeCharacteristic(toSub) }
        }
        finish("sending", started)
    }

    override fun close() {
        if (::gatt.isInitialized) { gatt.disconnect(); gatt.close() }
        done.close()
        packets.close()
    }

    companion object {
        suspend fun open(context: Context, name: String): BleLink {
            val device = withTimeoutOrNull(12_000) { find(context, name) }
                ?: throw IOException("Can't find $name. It is only reachable at the surface and nearby.")
            val link = BleLink()
            try { link.open(context, device) } catch (e: Throwable) { link.close(); throw e }
            return link
        }

        private suspend fun find(context: Context, name: String): BluetoothDevice = suspendCancellableCoroutine { cont ->
            val scanner = context.getSystemService(BluetoothManager::class.java)?.adapter?.bluetoothLeScanner
            if (scanner == null) {
                cont.resumeWithException(IOException("Turn on Bluetooth first"))
                return@suspendCancellableCoroutine
            }
            val callback = object : ScanCallback() {
                override fun onScanResult(type: Int, result: ScanResult) {
                    val seen = result.scanRecord?.deviceName
                    if ((seen == null || seen == name) && cont.isActive) { scanner.stopScan(this); cont.resume(result.device) }
                }

                override fun onScanFailed(code: Int) {
                    if (cont.isActive) cont.resumeWithException(IOException("Bluetooth scan failed ($code)"))
                }
            }
            cont.invokeOnCancellation { runCatching { scanner.stopScan(callback) } }
            scanner.startScan(
                listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(SERVICE)).build()),
                ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), callback,
            )
        }
    }
}
