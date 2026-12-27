package ua.edu.nure.pasture.ble

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.*
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.content.pm.PackageManager
import android.location.LocationManager
import android.os.Build
import android.os.ParcelUuid
import androidx.core.content.ContextCompat
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull

internal enum class LinkStage { Connecting, Pairing, Reading }
internal data class NearbyStation(val device: BluetoothDevice, val address: String, val rssi: Int)

internal fun blePermissions() = if (Build.VERSION.SDK_INT >= 31)
    arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)
else arrayOf(Manifest.permission.ACCESS_FINE_LOCATION)

internal fun bleGranted(context: Context) = blePermissions().all {
    ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED
}

@SuppressLint("MissingPermission")
internal class AndroidBle(context: Context) {
    private val app = context.applicationContext
    private val adapter get() = app.getSystemService(BluetoothManager::class.java)?.adapter

    fun check(scanning: Boolean) {
        if (!app.packageManager.hasSystemFeature(PackageManager.FEATURE_BLUETOOTH_LE) || adapter == null) {
            throw BleException(BleProblem.Unsupported)
        }
        if (!bleGranted(app)) throw BleException(BleProblem.Permission)
        if (adapter?.isEnabled != true) throw BleException(BleProblem.Disabled)
        if (scanning && Build.VERSION.SDK_INT < 31 && !app.getSystemService(LocationManager::class.java).isLocationEnabledCompat()) {
            throw BleException(BleProblem.Location)
        }
    }

    suspend fun scan(): List<NearbyStation> {
        check(scanning = true)
        val scanner = adapter?.bluetoothLeScanner ?: throw BleException(BleProblem.Disabled)
        val found = ConcurrentHashMap<String, NearbyStation>()
        val failed = CompletableDeferred<Unit>()
        val callback = object : ScanCallback() {
            override fun onScanResult(callbackType: Int, result: ScanResult) {
                val address = result.device.address
                if (found.size < 30 || found.containsKey(address)) found[address] = NearbyStation(result.device, address, result.rssi)
            }
            override fun onScanFailed(errorCode: Int) { failed.complete(Unit) }
        }
        try {
            scanner.startScan(listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(serviceUuid)).build()),
                ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), callback)
            if (withTimeoutOrNull(9_000L) { failed.await(); true } == true) throw BleException(BleProblem.Scan)
        } finally {
            runCatching { scanner.stopScan(callback) }
        }
        check(scanning = false)
        return found.values.sortedByDescending { it.rssi }
    }

    suspend fun <T> connect(device: NearbyStation, progress: (LinkStage) -> Unit, block: suspend (BleTransport) -> T): T {
        check(scanning = false)
        return withTimeoutOrNull(120_000L) {
            progress(LinkStage.Connecting)
            val link = GattLink(app, device.device)
            try {
                link.open()
                // ESP32 запускає SMP на onConnect. Захищене читання чекає системного діалогу з кодом.
                progress(LinkStage.Pairing)
                link.secure()
                progress(LinkStage.Reading)
                TransferResult(block(link))
            } finally {
                link.close()
            }
        }?.value ?: throw BleException(BleProblem.Timeout)
    }
}

private data class TransferResult<T>(val value: T)
private fun LocationManager.isLocationEnabledCompat() = if (Build.VERSION.SDK_INT >= 28) isLocationEnabled else
    isProviderEnabled(LocationManager.GPS_PROVIDER) || isProviderEnabled(LocationManager.NETWORK_PROVIDER)

private sealed interface GattEvent {
    data object Connected : GattEvent
    data object Disconnected : GattEvent
    data class Services(val status: Int) : GattEvent
    data class Mtu(val mtu: Int, val status: Int) : GattEvent
    data class Read(val uuid: UUID, val value: ByteArray, val status: Int) : GattEvent
    data class Write(val uuid: UUID, val status: Int) : GattEvent
}

@SuppressLint("MissingPermission")
@Suppress("DEPRECATION")
private class GattLink(private val context: Context, private val device: BluetoothDevice) : BleTransport {
    private val events = Channel<GattEvent>(32)
    private var gatt: BluetoothGatt? = null
    private lateinit var info: BluetoothGattCharacteristic
    private lateinit var ctrl: BluetoothGattCharacteristic
    private lateinit var output: BluetoothGattCharacteristic
    private lateinit var verifiedInfo: ByteArray
    override var mtu = 23
        private set

    private val callback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            when {
                status != BluetoothGatt.GATT_SUCCESS || newState == BluetoothProfile.STATE_DISCONNECTED ->
                    events.trySend(GattEvent.Disconnected)
                newState == BluetoothProfile.STATE_CONNECTED -> events.trySend(GattEvent.Connected)
            }
        }
        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            events.trySend(GattEvent.Services(status))
        }
        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) {
            events.trySend(GattEvent.Mtu(mtu, status))
        }
        override fun onCharacteristicRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic,
                                          value: ByteArray, status: Int) {
            events.trySend(GattEvent.Read(characteristic.uuid, value.copyOf(), status))
        }
        override fun onCharacteristicRead(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            if (Build.VERSION.SDK_INT < 33) events.trySend(GattEvent.Read(characteristic.uuid,
                characteristic.value?.copyOf() ?: byteArrayOf(), status))
        }
        override fun onCharacteristicWrite(gatt: BluetoothGatt, characteristic: BluetoothGattCharacteristic, status: Int) {
            events.trySend(GattEvent.Write(characteristic.uuid, status))
        }
    }

    suspend fun open() {
        val connection = device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
            ?: throw BleException(BleProblem.Connection)
        gatt = connection
        await<GattEvent.Connected>(12_000L)
        if (!connection.discoverServices() || await<GattEvent.Services>().status != BluetoothGatt.GATT_SUCCESS) {
            throw BleException(BleProblem.Connection)
        }
        val service = connection.getService(serviceUuid) ?: throw BleException(BleProblem.Protocol)
        info = service.characteristic(informationUuid, BluetoothGattCharacteristic.PROPERTY_READ)
        ctrl = service.characteristic(controlUuid, BluetoothGattCharacteristic.PROPERTY_WRITE)
        output = service.characteristic(dataUuid, BluetoothGattCharacteristic.PROPERTY_READ)
        if (connection.requestMtu(247)) {
            val result = await<GattEvent.Mtu>()
            if (result.status == BluetoothGatt.GATT_SUCCESS && result.mtu in 23..517) mtu = result.mtu
        }
    }

    suspend fun secure() {
        verifiedInfo = withTimeoutOrNull(42_000L) {
            var value: ByteArray? = null
            while (value == null) {
                val response = read(info, 40_000L)
                when {
                    response.status == BluetoothGatt.GATT_SUCCESS && response.value.firstOrNull() == 1.toByte() ->
                        value = response.value.also { ua.edu.nure.pasture.ble.information(it) }
                    response.status in setOf(BluetoothGatt.GATT_INSUFFICIENT_AUTHENTICATION,
                        BluetoothGatt.GATT_INSUFFICIENT_ENCRYPTION, BluetoothGatt.GATT_INSUFFICIENT_AUTHORIZATION) ||
                        (response.status == BluetoothGatt.GATT_SUCCESS && response.value.isNotEmpty() && response.value.all { it == 0.toByte() }) ->
                        delay(350)
                    else -> throw BleException(BleProblem.Pairing)
                }
            }
            value
        } ?: throw BleException(BleProblem.Pairing)
    }

    override suspend fun information() = verifiedInfo

    override suspend fun command(bytes: ByteArray) {
        val connection = gatt ?: throw BleException(BleProblem.Connection)
        val type = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
        val started = if (Build.VERSION.SDK_INT >= 33) {
            connection.writeCharacteristic(ctrl, bytes, type) == BluetoothStatusCodes.SUCCESS
        } else {
            ctrl.writeType = type
            ctrl.value = bytes
            connection.writeCharacteristic(ctrl)
        }
        if (!started) throw BleException(BleProblem.Connection)
        checkStatus(await<GattEvent.Write>(matching = { it.uuid == controlUuid }).status)
    }

    override suspend fun data(): ByteArray = read(output).also { checkStatus(it.status) }.value

    private suspend fun read(characteristic: BluetoothGattCharacteristic, timeout: Long = 6_000L): GattEvent.Read {
        if (gatt?.readCharacteristic(characteristic) != true) throw BleException(BleProblem.Connection)
        return await(timeout) { it.uuid == characteristic.uuid }
    }

    private fun checkStatus(status: Int) {
        if (status == BluetoothGatt.GATT_SUCCESS) return
        if (status in listOf(5, 8, 15)) throw BleException(BleProblem.Access)
        throw BleException(BleProblem.Connection)
    }

    private suspend inline fun <reified T : GattEvent> await(
        timeout: Long = 8_000L, crossinline matching: (T) -> Boolean = { true },
    ): T = withTimeoutOrNull(timeout) {
        var match: T? = null
        while (match == null) {
            val event = events.receive()
            if (event == GattEvent.Disconnected) throw BleException(BleProblem.Connection)
            if (event is T && matching(event)) match = event
        }
        match
    } ?: throw BleException(BleProblem.Timeout)

    private fun BluetoothGattService.characteristic(uuid: UUID, property: Int): BluetoothGattCharacteristic =
        getCharacteristic(uuid)?.takeIf { it.properties and property != 0 } ?: throw BleException(BleProblem.Protocol)

    fun close() {
        gatt?.let { connection ->
            runCatching { connection.disconnect() }
            runCatching { connection.close() }
        }
        events.close()
    }
}

