package io.github.reedsha.nofaith.usbtunnel

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ActivityInfo
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.Environment
import android.os.ParcelFileDescriptor
import android.provider.MediaStore
import android.util.Base64
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream

@CapacitorPlugin(name = "FaithUsbTunnel")
class FaithUsbTunnelPlugin : Plugin() {

    companion object {
        private const val ACTION_USB_PERMISSION = "io.github.reedsha.nofaith.USB_PERMISSION"
        private const val LOCAL_PORT = 18080
    }

    private lateinit var usbManager: UsbManager
    private lateinit var bridge: FmuxBridge
    private var accessoryPfd: ParcelFileDescriptor? = null
    private var receiverRegistered = false

    private val usbReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            when (intent.action) {
                ACTION_USB_PERMISSION -> {
                    val acc = getAccessoryExtra(intent)
                    val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
                    if (granted && acc != null) {
                        openAccessory(acc)
                    }
                }
                UsbManager.ACTION_USB_ACCESSORY_ATTACHED -> {
                    scanAndConnect()
                }
                UsbManager.ACTION_USB_ACCESSORY_DETACHED -> {
                    closeAccessory()
                }
            }
        }
    }

    override fun load() {
        super.load()
        usbManager = context.getSystemService(Context.USB_SERVICE) as UsbManager
        bridge = FmuxBridge(LOCAL_PORT) { isConn ->
            emitTunnelState(isConn)
        }
        bridge.startServer()

        val filter = IntentFilter().apply {
            addAction(ACTION_USB_PERMISSION)
            addAction(UsbManager.ACTION_USB_ACCESSORY_ATTACHED)
            addAction(UsbManager.ACTION_USB_ACCESSORY_DETACHED)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.registerReceiver(usbReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            context.registerReceiver(usbReceiver, filter)
        }
        receiverRegistered = true

        scanAndConnect()
    }

    override fun handleOnNewIntent(intent: Intent) {
        super.handleOnNewIntent(intent)
        if (intent.action == UsbManager.ACTION_USB_ACCESSORY_ATTACHED) {
            scanAndConnect()
        }
    }

    override fun handleOnDestroy() {
        closeAccessory()
        bridge.shutdown()
        if (receiverRegistered) {
            try { context.unregisterReceiver(usbReceiver) } catch (_: Exception) {}
            receiverRegistered = false
        }
        super.handleOnDestroy()
    }

    @PluginMethod
    fun getStatus(call: PluginCall) {
        val obj = JSObject().apply {
            put("connected", bridge.isConnected())
            put("transport", if (bridge.isConnected()) "aoa" else "none")
            put("localPort", LOCAL_PORT)
        }
        call.resolve(obj)
    }

    @PluginMethod
    fun reconnect(call: PluginCall) {
        scanAndConnect()
        call.resolve(JSObject().put("ok", true))
    }

    @PluginMethod
    fun saveMedia(call: PluginCall) {
        val dataBase64 = call.getString("dataBase64")
        val filename = call.getString("filename") ?: "faith-${System.currentTimeMillis()}.bin"
        val mimeType = call.getString("mimeType") ?: "application/octet-stream"
        if (dataBase64.isNullOrEmpty()) {
            call.reject("Missing dataBase64")
            return
        }
        try {
            val bytes = Base64.decode(dataBase64, Base64.DEFAULT)
            val location = writeMediaToDevice(bytes, filename, mimeType)
            val obj = JSObject().apply {
                put("ok", true)
                put("location", location)
            }
            call.resolve(obj)
        } catch (e: Exception) {
            call.reject("Failed to save media: ${e.message}", e)
        }
    }

    @PluginMethod
    @Suppress("DEPRECATION")
    fun setFlightMode(call: PluginCall) {
        val enabled = call.getBoolean("enabled") ?: false
        val act = activity
        if (act == null) {
            call.reject("No active Android activity")
            return
        }
        act.runOnUiThread {
            try {
                if (enabled) {
                    act.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                    act.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        act.window.insetsController?.let { ctrl ->
                            ctrl.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                            ctrl.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                        }
                    } else {
                        act.window.decorView.systemUiVisibility = (
                            View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                                or View.SYSTEM_UI_FLAG_FULLSCREEN
                                or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                                or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                                or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        )
                    }
                } else {
                    act.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
                    act.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        act.window.insetsController?.show(
                            WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars()
                        )
                    } else {
                        act.window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_VISIBLE
                    }
                }
                val obj = JSObject().apply {
                    put("ok", true)
                    put("landscape", enabled)
                }
                call.resolve(obj)
            } catch (e: Exception) {
                call.reject("Failed to set flight mode: ${e.message}", e)
            }
        }
    }

    private fun scanAndConnect() {
        if (bridge.isConnected()) return
        val list = usbManager.accessoryList ?: return
        val acc = list.firstOrNull {
            it.manufacturer == "NoFaith" && it.model == "FaithMini"
        } ?: list.firstOrNull() ?: return

        if (usbManager.hasPermission(acc)) {
            openAccessory(acc)
        } else {
            val permIntent = Intent(ACTION_USB_PERMISSION).apply {
                setPackage(context.packageName)
            }
            val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            } else {
                PendingIntent.FLAG_UPDATE_CURRENT
            }
            val pi = PendingIntent.getBroadcast(context, 0, permIntent, flags)
            usbManager.requestPermission(acc, pi)
        }
    }

    private fun openAccessory(acc: UsbAccessory) {
        closeAccessory()
        val pfd = usbManager.openAccessory(acc) ?: return
        accessoryPfd = pfd
        val fd = pfd.fileDescriptor
        val input = FileInputStream(fd)
        val output = FileOutputStream(fd)
        Thread {
            bridge.attachTransport(input, output) {
                closeAccessory()
            }
        }.start()
    }

    private fun closeAccessory() {
        bridge.detachTransport()
        try { accessoryPfd?.close() } catch (_: Exception) {}
        accessoryPfd = null
    }

    private fun emitTunnelState(connected: Boolean) {
        val obj = JSObject().apply {
            put("connected", connected)
            put("transport", if (connected) "aoa" else "none")
            put("localPort", LOCAL_PORT)
        }
        notifyListeners("tunnelState", obj, true)
    }

    @Suppress("DEPRECATION")
    private fun getAccessoryExtra(intent: Intent): UsbAccessory? {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent.getParcelableExtra(UsbManager.EXTRA_ACCESSORY, UsbAccessory::class.java)
        } else {
            intent.getParcelableExtra(UsbManager.EXTRA_ACCESSORY)
        }
    }

    private fun writeMediaToDevice(bytes: ByteArray, filename: String, mimeType: String): String {
        val isVideo = mimeType.startsWith("video/")
        val isImage = mimeType.startsWith("image/")
        val resolver = context.contentResolver

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val (collection, relPath) = when {
                isVideo -> MediaStore.Video.Media.EXTERNAL_CONTENT_URI to "${Environment.DIRECTORY_MOVIES}/FaithMini"
                isImage -> MediaStore.Images.Media.EXTERNAL_CONTENT_URI to "${Environment.DIRECTORY_PICTURES}/FaithMini"
                else -> MediaStore.Downloads.EXTERNAL_CONTENT_URI to "${Environment.DIRECTORY_DOWNLOADS}/FaithMini"
            }
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, filename)
                put(MediaStore.MediaColumns.MIME_TYPE, mimeType)
                put(MediaStore.MediaColumns.RELATIVE_PATH, relPath)
            }
            val uri = resolver.insert(collection, values)
                ?: throw IllegalStateException("MediaStore insert returned null")
            resolver.openOutputStream(uri)?.use { it.write(bytes) }
                ?: throw IllegalStateException("Failed to open MediaStore output stream")
            return "$relPath/$filename"
        }

        val dir = context.getExternalFilesDir(
            if (isVideo) Environment.DIRECTORY_MOVIES else Environment.DIRECTORY_PICTURES
        ) ?: context.filesDir
        val out = File(dir, filename)
        FileOutputStream(out).use { it.write(bytes) }
        return out.absolutePath
    }
}
