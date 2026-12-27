package ua.edu.nure.pasture.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.net.Uri
import android.os.Bundle
import android.os.Build
import android.os.Looper
import android.os.SystemClock
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.time.Instant
import java.util.UUID
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import ua.edu.nure.pasture.R
import ua.edu.nure.pasture.repository.*

internal fun cameraFile(context: Context, id: UUID) = File(context.cacheDir, "field-camera/$id.jpg")
internal fun cameraUri(context: Context, file: File): Uri =
    FileProvider.getUriForFile(context, "${context.packageName}.camera", file)

internal fun locationAllowed(context: Context, permission: String) =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

internal class FieldDeviceException(val messageId: Int) : IOException()

@SuppressLint("MissingPermission")
internal suspend fun currentCoordinates(context: Context): Coordinates {
    val manager = context.getSystemService(LocationManager::class.java)
    val fine = locationAllowed(context, Manifest.permission.ACCESS_FINE_LOCATION)
    if (!fine && !locationAllowed(context, Manifest.permission.ACCESS_COARSE_LOCATION)) {
        throw FieldDeviceException(R.string.gps_permission)
    }
    val providers = (if (fine) listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
        else listOf(LocationManager.NETWORK_PROVIDER)).filter { manager.isProviderEnabled(it) }
    if (providers.isEmpty()) throw FieldDeviceException(R.string.gps_disabled)
    val location = try {
        withTimeoutOrNull(15_000L) {
            suspendCancellableCoroutine<Location?> { continuation ->
                var registered = false
                val listener = object : LocationListener {
                    override fun onProviderEnabled(provider: String) = Unit
                    override fun onProviderDisabled(provider: String) = Unit
                    @Deprecated("Android API 29")
                    override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit

                    override fun onLocationChanged(location: Location) {
                        if (continuation.isActive && SystemClock.elapsedRealtimeNanos() - location.elapsedRealtimeNanos in 0..30_000_000_000L) {
                            manager.removeUpdates(this)
                            continuation.resume(location)
                        }
                    }
                }
                continuation.invokeOnCancellation { manager.removeUpdates(listener) }
                for (provider in providers) {
                    try {
                        manager.requestLocationUpdates(provider, 0L, 0f, listener, Looper.getMainLooper())
                        registered = true
                    } catch (_: IllegalArgumentException) { /* Інший дозволений провайдер ще може відповісти. */ }
                }
                if (!registered && continuation.isActive) continuation.resume(null)
            }
        }
    } catch (_: SecurityException) {
        throw FieldDeviceException(R.string.gps_permission)
    } ?: throw FieldDeviceException(R.string.gps_unavailable)
    return Coordinates.from(location.latitude, location.longitude)
}

internal suspend fun preparePhoto(context: Context, source: Uri, captured: Instant?): LocalPhoto {
    val id = UUID.randomUUID()
    val folder = File(context.cacheDir, "field-photos")
    val input = File(folder, "$id.input")
    val output = File(folder, "$id.image")
    try {
        return withContext(Dispatchers.IO) {
            folder.mkdirs()
            context.contentResolver.openInputStream(source)?.use { stream ->
                input.outputStream().use { sink ->
                    val buffer = ByteArray(8192)
                    var total = 0
                    while (true) {
                        val size = stream.read(buffer)
                        if (size == -1) break
                        total += size
                        if (total > PHOTO_LIMIT) throw FieldDeviceException(R.string.photo_size_error)
                        sink.write(buffer, 0, size)
                    }
                }
            } ?: throw FieldDeviceException(R.string.photo_format_error)
            val mime = input.inputStream().buffered().use(::imageMime)
                ?: throw FieldDeviceException(R.string.photo_format_error)
            if (mime == "image/jpeg" && !java.io.RandomAccessFile(input, "r").use {
                    if (it.length() < 4) false else { it.seek(it.length() - 2); it.readUnsignedShort() == 0xffd9 }
                }) throw FieldDeviceException(R.string.photo_format_error)
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(input.path, bounds)
            if (bounds.outWidth <= 0 || bounds.outHeight <= 0 || bounds.outMimeType != mime) {
                throw FieldDeviceException(R.string.photo_format_error)
            }
            if (bounds.outWidth.toLong() * bounds.outHeight > PHOTO_PIXELS) throw FieldDeviceException(R.string.photo_size_error)
            val bitmap = if (Build.VERSION.SDK_INT >= 28) {
                ImageDecoder.decodeBitmap(ImageDecoder.createSource(input)) { decoder, _, _ ->
                    decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                }
            } else BitmapFactory.decodeFile(input.path) ?: throw FieldDeviceException(R.string.photo_format_error)
            try {
                val format = if (mime == "image/png") Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG
                if (!output.outputStream().use { bitmap.compress(format, 92, it) }) {
                    throw FieldDeviceException(R.string.photo_format_error)
                }
            } finally {
                bitmap.recycle()
            }
            if (output.length() !in 1L..PHOTO_LIMIT.toLong()) throw FieldDeviceException(R.string.photo_size_error)
            // Хешуємо новий файл: кодування Bitmap прибирає EXIF, включно з GPS.
            val bytes = output.readBytes()
            LocalPhoto(id, output, mime, bytes.size, sha256(bytes), captured)
        }
    } catch (error: Exception) {
        output.delete()
        throw error
    } finally {
        input.delete()
    }
}

internal fun imageMime(input: InputStream): String? {
    val stream = java.io.DataInputStream(input)
    return try {
        val marker = stream.readUnsignedShort()
        if (marker == 0xffd8) return if (stream.readUnsignedByte() == 0xff) "image/jpeg" else null
        if (marker != 0x8950 || stream.readUnsignedShort() != 0x4e47 || stream.readInt() != 0x0d0a1a0a) return null
        var bytes = 8L
        var first = true
        var hasData = false
        while (bytes < PHOTO_LIMIT) {
            val size = stream.readInt()
            val kind = stream.readInt()
            bytes += size.toLong() + 12
            if (size < 0 || bytes > PHOTO_LIMIT || (first && (kind != 0x49484452 || size != 13))) return null
            first = false
            when (kind) {
                0x6163544c, 0x6663544c, 0x66644154 -> return null // APNG
                0x49444154 -> hasData = true
                0x49454e44 -> {
                    stream.readInt() // CRC
                    return if (size == 0 && hasData && stream.read() == -1) "image/png" else null
                }
            }
            if (stream.skipBytes(size + 4) != size + 4) return null
        }
        null
    } catch (_: IOException) { null }
}

