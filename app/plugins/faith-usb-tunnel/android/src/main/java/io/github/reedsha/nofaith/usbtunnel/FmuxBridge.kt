package io.github.reedsha.nofaith.usbtunnel

import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

/**
 * FMUX v1 client-side bridge for Android.
 * Listens on 127.0.0.1:localPort and multiplexes local WebView HTTP/WS sockets
 * over a single bidirectional USB bulk stream (Android Open Accessory).
 */
class FmuxBridge(
    private val localPort: Int = 18080,
    private val onStateChange: (Boolean) -> Unit
) {
    companion object {
        const val MAGIC_0: Byte = 0x46 // 'F'
        const val MAGIC_1: Byte = 0x4D // 'M'
        const val HDR_LEN = 8
        const val MAX_PAYLOAD = 16000

        const val TYPE_OPEN: Byte = 1
        const val TYPE_DATA: Byte = 2
        const val TYPE_CLOSE: Byte = 3
        const val TYPE_PING: Byte = 4
        const val TYPE_PONG: Byte = 5
    }

    private val running = AtomicBoolean(false)
    private val connected = AtomicBoolean(false)
    private val nextStreamId = AtomicInteger(1)
    private val txLock = Any()
    private val streams = ConcurrentHashMap<Int, Socket>()
    private val executor = Executors.newCachedThreadPool()
    private val scheduler = Executors.newSingleThreadScheduledExecutor()

    @Volatile
    private var serverSocket: ServerSocket? = null
    @Volatile
    private var outStream: OutputStream? = null
    @Volatile
    private var pingFuture: ScheduledFuture<*>? = null

    fun isConnected(): Boolean = connected.get()

    fun startServer() {
        if (serverSocket != null) return
        running.set(true)
        executor.execute {
            try {
                val ss = ServerSocket(localPort, 32, InetAddress.getByName("127.0.0.1"))
                ss.reuseAddress = true
                serverSocket = ss
                while (running.get()) {
                    val client = ss.accept()
                    client.tcpNoDelay = true
                    if (!connected.get()) {
                        try { client.close() } catch (_: Exception) {}
                        continue
                    }
                    val sid = allocStreamId()
                    streams[sid] = client
                    if (!sendFrame(TYPE_OPEN, sid, ByteArray(0), 0)) {
                        closeStream(sid, false)
                        try { client.close() } catch (_: Exception) {}
                        continue
                    }
                    executor.execute { pumpLocalToUsb(sid, client) }
                }
            } catch (_: Exception) {
                // Server stopped
            } finally {
                serverSocket = null
            }
        }
    }

    fun attachTransport(input: InputStream, output: OutputStream, onClosed: () -> Unit) {
        detachTransport()
        outStream = output
        connected.set(true)
        onStateChange(true)

        pingFuture = scheduler.scheduleAtFixedRate({
            if (connected.get()) {
                if (!sendFrame(TYPE_PING, 0, ByteArray(0), 0)) {
                    detachTransport()
                }
            }
        }, 3, 3, TimeUnit.SECONDS)

        // Android f_accessory requires reads with a 16384-byte buffer.
        val readBuf = ByteArray(16384)
        var rxBuf = ByteArray(32768)
        var rxLen = 0

        try {
            while (running.get() && connected.get()) {
                val n = input.read(readBuf)
                if (n < 0) break
                if (n == 0) continue
                if (rxLen + n > rxBuf.size) {
                    val grown = ByteArray(rxBuf.size * 2)
                    System.arraycopy(rxBuf, 0, grown, 0, rxLen)
                    rxBuf = grown
                }
                System.arraycopy(readBuf, 0, rxBuf, rxLen, n)
                rxLen += n

                var offset = 0
                while (rxLen - offset >= HDR_LEN) {
                    if (rxBuf[offset] != MAGIC_0 || rxBuf[offset + 1] != MAGIC_1) {
                        offset++
                        continue
                    }
                    val type = rxBuf[offset + 2]
                    val sid = ((rxBuf[offset + 4].toInt() and 0xFF) shl 8) or
                        (rxBuf[offset + 5].toInt() and 0xFF)
                    val plen = ((rxBuf[offset + 6].toInt() and 0xFF) shl 8) or
                        (rxBuf[offset + 7].toInt() and 0xFF)
                    if (plen > MAX_PAYLOAD) {
                        offset += 2
                        continue
                    }
                    val total = HDR_LEN + plen
                    if (rxLen - offset < total) break

                    handleFrame(type, sid, rxBuf, offset + HDR_LEN, plen)
                    offset += total
                }
                if (offset > 0) {
                    val rem = rxLen - offset
                    if (rem > 0) {
                        System.arraycopy(rxBuf, offset, rxBuf, 0, rem)
                    }
                    rxLen = rem
                }
            }
        } catch (_: Exception) {
            // Cable unplugged or stream closed
        } finally {
            detachTransport()
            onClosed()
        }
    }

    fun detachTransport() {
        val wasConnected = connected.getAndSet(false)
        pingFuture?.cancel(true)
        pingFuture = null
        outStream = null

        val ids = streams.keys.toList()
        for (id in ids) {
            closeStream(id, false)
        }
        if (wasConnected) {
            onStateChange(false)
        }
    }

    fun shutdown() {
        running.set(false)
        detachTransport()
        try { serverSocket?.close() } catch (_: Exception) {}
        serverSocket = null
        scheduler.shutdownNow()
        executor.shutdownNow()
    }

    private fun allocStreamId(): Int {
        while (true) {
            val id = nextStreamId.getAndIncrement() and 0xFFFF
            if (id == 0) continue
            if (!streams.containsKey(id)) return id
        }
    }

    private fun handleFrame(type: Byte, sid: Int, buf: ByteArray, off: Int, len: Int) {
        when (type) {
            TYPE_DATA -> {
                val sock = streams[sid] ?: return
                try {
                    val os = sock.getOutputStream()
                    os.write(buf, off, len)
                    os.flush()
                } catch (_: Exception) {
                    closeStream(sid, true)
                }
            }
            TYPE_CLOSE -> closeStream(sid, false)
            TYPE_PING -> sendFrame(TYPE_PONG, 0, ByteArray(0), 0)
            else -> Unit
        }
    }

    private fun pumpLocalToUsb(sid: Int, sock: Socket) {
        val buf = ByteArray(MAX_PAYLOAD)
        try {
            val ins = sock.getInputStream()
            while (connected.get() && running.get()) {
                val n = ins.read(buf)
                if (n <= 0) break
                if (!sendFrame(TYPE_DATA, sid, buf, n)) break
            }
        } catch (_: Exception) {
            // Closed
        } finally {
            val removed = streams.remove(sid)
            try { sock.close() } catch (_: Exception) {}
            if (removed != null && connected.get()) {
                sendFrame(TYPE_CLOSE, sid, ByteArray(0), 0)
            }
        }
    }

    private fun closeStream(sid: Int, sendClose: Boolean) {
        val sock = streams.remove(sid)
        if (sock != null) {
            try { sock.shutdownInput() } catch (_: Exception) {}
            try { sock.shutdownOutput() } catch (_: Exception) {}
            try { sock.close() } catch (_: Exception) {}
        }
        if (sendClose && connected.get()) {
            sendFrame(TYPE_CLOSE, sid, ByteArray(0), 0)
        }
    }

    private fun sendFrame(type: Byte, sid: Int, payload: ByteArray, len: Int): Boolean {
        val out = outStream ?: return false
        val frame = ByteArray(HDR_LEN + len)
        frame[0] = MAGIC_0
        frame[1] = MAGIC_1
        frame[2] = type
        frame[3] = 0
        frame[4] = ((sid ushr 8) and 0xFF).toByte()
        frame[5] = (sid and 0xFF).toByte()
        frame[6] = ((len ushr 8) and 0xFF).toByte()
        frame[7] = (len and 0xFF).toByte()
        if (len > 0) {
            System.arraycopy(payload, 0, frame, HDR_LEN, len)
        }
        return try {
            synchronized(txLock) {
                out.write(frame)
                out.flush()
            }
            true
        } catch (_: Exception) {
            false
        }
    }
}
