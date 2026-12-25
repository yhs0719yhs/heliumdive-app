package app.heliumdive

import android.app.Application
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import app.heliumdive.core.Controller
import app.heliumdive.core.Face
import app.heliumdive.core.Jev
import app.heliumdive.core.Memory
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.launch

/** Holds what lives as long as the process. Everything here runs on the main thread. */
class HeliumApp : Application() {
    val scope: CoroutineScope = MainScope()
    lateinit var helium: Helium
        private set
    lateinit var keys: Keys
        private set
    lateinit var controller: Controller
        private set
    /** Set while the accessibility service runs. */
    var hands: HandsService? = null
    /** "off", "connecting" or "listening" */
    var voice = "off"
        set(value) {
            field = value
            changed()
        }
    /** Active Lookout target description, or "" when not watching. */
    var watching = ""
        set(value) {
            field = value
            changed()
        }
    /** The open screen of the app, to be drawn anew. */
    var onChange: () -> Unit = {}

    override fun onCreate() {
        super.onCreate()
        it = this
        keys = Keys(this)
        helium = Helium(this)
        val phone = AndroidPhone(this)
        val jev = Jev(keyProvider = { keys.loadJev() })
        val face = object : Face {
            override fun state(text: String) { hands?.bubble?.state(text) }
            override fun confirm(reason: String, why: String) { hands?.bubble?.ask(reason, why) ?: controller.decide(false) }
            override fun confirmDone() { hands?.bubble?.askDone() }
            override fun answer(text: String, kind: String) { hands?.bubble?.answer(text, kind) }
            override fun lookout(what: String) { watching = what }
            override fun lookoutEnded() { hands?.bubble?.tell("지켜보기를 끝냈습니다.") }
            override fun notice(text: String) {
                hands?.bubble?.tell(text)
                notifyWatch(text)
            }
        }
        controller = Controller(
            scope, face, phone, Memory(File(filesDir, "memory.json")), helium.work, helium.work.path,
            jev = jev, differs = phone::differs,
        ) {
            helium.launch()
        }
    }

    private fun notifyWatch(text: String) {
        runCatching {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel("watch", "지켜보기", NotificationManager.IMPORTANCE_DEFAULT),
            )
            val note = Notification.Builder(this, "watch")
                .setSmallIcon(R.drawable.dot)
                .setContentTitle("HeliumDive 지켜보기")
                .setContentText(text.take(200))
                .setColor(Look.GOOD)
                .setAutoCancel(true)
                .build()
            manager.notify(2, note)
        }
    }

    /** Start agy ahead of time, so that the first request need not wait for it. */
    fun warmUp() = scope.launch(Dispatchers.Main) {
        if (hands != null && helium.installed && helium.signedIn()) runCatching { controller.prepare() }
    }

    fun request(text: String) = scope.launch { controller.request(text) }

    fun changed() {
        onChange()
        hands?.bubble?.refresh()
    }

    companion object {
        lateinit var it: HeliumApp
            private set
    }
}
