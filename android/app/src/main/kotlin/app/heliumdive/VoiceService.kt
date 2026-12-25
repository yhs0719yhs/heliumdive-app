package app.heliumdive

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.Bundle
import android.os.IBinder
import android.widget.Toast
import app.heliumdive.core.Sound
import app.heliumdive.core.Voice
import java.util.concurrent.LinkedBlockingQueue
import kotlin.concurrent.thread

/** Keeps the microphone open while the voice is on, with a notification that says so. */
class VoiceService : Service() {
    private val app get() = application as HeliumApp
    private var voice: Voice? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == STOP) {
            voice?.close() ?: stopSelf()
            return START_NOT_STICKY
        }
        startForeground(1, notification())
        if (voice?.running == true) return START_NOT_STICKY
        val key = app.keys.load()
        if (key == null) {
            tell("음성 키가 없습니다. PC에서 보내 주세요.")
            stopSelf()
            return START_NOT_STICKY
        }
        val controller = app.controller
        voice = Voice(
            app.scope,
            openSound = { PhoneSound(this, it) },
            onRequest = { words, context -> controller.request(words, context) },
            onStop = controller::stop,
            onState = { app.voice = it },
            isBusy = { controller.busy },
            onHold = { controller.engine.hold(it, "voice") },
            recall = controller::recall,
        ).apply {
            start(key.key, key.voice) { why ->
                if (why != null) tell(why)
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        voice?.close()
        super.onDestroy()
    }

    private fun tell(text: String) {
        app.hands?.bubble?.tell(text) ?: Toast.makeText(this, text, Toast.LENGTH_LONG).show()
    }

    private fun notification(): Notification {
        getSystemService(NotificationManager::class.java)
            .createNotificationChannel(NotificationChannel("voice", "음성", NotificationManager.IMPORTANCE_LOW))
        val stop = PendingIntent.getService(this, 0, Intent(this, VoiceService::class.java).setAction(STOP), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "voice")
            .setSmallIcon(R.drawable.mic)
            .setContentTitle("듣고 있습니다")
            .setContentText("마이크 소리가 Google로 전송됩니다. 90초 동안 조용하면 꺼집니다.")
            .setColor(Look.ACCENT)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, "끄기", stop).build())
            .build()
    }

    companion object {
        private const val STOP = "stop"
        fun stop(context: Context) {
            context.startService(Intent(context, VoiceService::class.java).setAction(STOP))
        }
    }
}

/** Opens the microphone from something visible, and asks for the permission the first time. */
class TalkActivity : Activity() {
    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) begin()
        else requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        if (results.firstOrNull() == PackageManager.PERMISSION_GRANTED) return begin()
        Toast.makeText(this, "마이크를 허용해야 말로 시킬 수 있습니다.", Toast.LENGTH_LONG).show()
        finish()
    }

    private fun begin() {
        startForegroundService(Intent(this, VoiceService::class.java))
        finish()
    }
}

/** Microphone and speaker with Android's echo cancellation, so that it does not hear itself. */
@SuppressLint("MissingPermission")
private class PhoneSound(context: Context, private val onInput: (ByteArray) -> Unit) : Sound {
    private val manager = context.getSystemService(AudioManager::class.java)
    private val modeBefore = manager.mode
    private val recorder = AudioRecord(
        MediaRecorder.AudioSource.VOICE_COMMUNICATION, 16_000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
        maxOf(AudioRecord.getMinBufferSize(16_000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT), 6400),
    )
    private val player: AudioTrack
    private val queue = LinkedBlockingQueue<ByteArray>()
    @Volatile private var open = true

    init {
        check(recorder.state == AudioRecord.STATE_INITIALIZED) { "마이크를 열 수 없습니다. 다른 앱이 쓰고 있는지 확인해 주세요." }
        manager.mode = AudioManager.MODE_IN_COMMUNICATION
        val headset = manager.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { it.type in HEADSETS }
        @Suppress("DEPRECATION")
        manager.isSpeakerphoneOn = !headset
        player = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build(),
            )
            .setAudioFormat(
                AudioFormat.Builder().setSampleRate(24_000).setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build(),
            )
            .setBufferSizeInBytes(maxOf(AudioTrack.getMinBufferSize(24_000, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT), 9600))
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
    }

    override fun start() {
        recorder.startRecording()
        player.play()
        thread(name = "microphone") {
            while (open) {
                val block = ByteArray(1280) // 40 ms
                val size = recorder.read(block, 0, block.size)
                if (size <= 0) break
                onInput(if (size == block.size) block else block.copyOf(size))
            }
            recorder.release()
        }
        thread(name = "speaker") {
            while (true) {
                val sound = queue.take()
                if (!open) break
                // In small pieces, so that silence() takes effect at once.
                for (start in sound.indices step 1920) {
                    if (!open || hushed) break
                    player.write(sound, start, minOf(1920, sound.size - start))
                }
                if (queue.isEmpty()) hushed = false
            }
            player.release()
        }
    }

    @Volatile private var hushed = false

    override fun play(pcm: ByteArray) {
        hushed = false
        queue.put(pcm)
    }

    override fun silence() {
        queue.clear()
        hushed = true
        player.pause()
        player.flush()
        player.play()
    }

    override fun close() {
        open = false
        runCatching { recorder.stop() }
        queue.put(ByteArray(0))
        @Suppress("DEPRECATION")
        manager.isSpeakerphoneOn = false
        manager.mode = modeBefore
    }

    private companion object {
        val HEADSETS = setOf(
            AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_USB_HEADSET,
            AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_BLE_HEADSET,
        )
    }
}
