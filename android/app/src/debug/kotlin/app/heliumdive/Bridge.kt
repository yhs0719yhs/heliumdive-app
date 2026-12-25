package app.heliumdive

import android.content.Context
import app.heliumdive.core.Agy
import java.io.File
import java.net.Socket

/**
 * Test build only. A virtual phone cannot run agy, so it uses the one on the PC when the file
 * files/bridge names a port there. tools/bridge.py is the other end.
 */
fun bridge(context: Context): (() -> Agy)? {
    val port = runCatching { File(context.filesDir, "bridge").readText().trim().toInt() }.getOrNull() ?: return null
    return {
        val socket = Socket("10.0.2.2", port) // the PC, as a virtual phone sees it
        Agy(socket.getOutputStream(), socket.getInputStream(), "".byteInputStream()) { socket.close() }
    }
}
