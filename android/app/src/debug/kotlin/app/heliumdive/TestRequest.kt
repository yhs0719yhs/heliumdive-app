package app.heliumdive

import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.util.Log
import kotlinx.coroutines.launch

/** Test build only: takes a request from adb, which cannot type Korean. */
class TestRequest : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val text = String(android.util.Base64.decode(intent.getStringExtra("text")!!, 0))
        if (intent.hasExtra("copy")) {
            context.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("", text))
            return
        }
        HeliumApp.it.scope.launch {
            val start = System.nanoTime()
            val answer = HeliumApp.it.controller.request(text)
            Log.i("HeliumTest", "%.1f s: %s".format((System.nanoTime() - start) / 1e9, answer))
        }
    }
}
