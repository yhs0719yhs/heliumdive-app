package app.heliumdive.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeout

/**
 * Keeps an eye on the phone screen and reports when what the user waits for has happened.
 * Comparing frames is free locally; [decide] (backed by Jev) is called only when the screen changes.
 */
class Lookout(
    val what: String,
    private val capture: suspend () -> ByteArray,
    private val differs: (ByteArray, ByteArray) -> Boolean,
    private val decide: suspend (what: String, start: ByteArray?, now: ByteArray, reported: String, own: String) -> String,
    private val onEvent: suspend (Lookout, String) -> Unit,
    private val isBusy: () -> Boolean = { false },
    val repeat: Boolean = false,
    val act: Boolean = false,
    val asked: String = "",
    start: ByteArray? = null,
    val number: Int = 0,
    private val pollMillis: Long = POLL_MILLIS,
    private val quickMillis: Long = QUICK_MILLIS,
    private val slowMillis: Long = SLOW_MILLIS,
    private val answerMillis: Long = ANSWER_MILLIS,
    private val retryMillis: List<Long> = RETRY_MILLIS,
) {
    var own = ""
    val followUps = mutableListOf<Long>()
    private var startFrame: ByteArray? = start
    private var reported = ""

    suspend fun run() {
        var failures = 0
        var pause = quickMillis
        var askedAt = -1_000_000L
        var wasBusy = false
        var seen: ByteArray? = null
        while (true) {
            val busy = isBusy()
            if (wasBusy && !busy) pause = quickMillis // check immediately after a request finishes
            wasBusy = busy
            val now = if (busy) null else runCatching { capture() }.getOrNull()
            val current = System.nanoTime() / 1_000_000
            val waited = current - askedAt
            val changed = now != null && (seen == null || differs(seen, now))
            if (now != null && !changed && waited > pause) pause = quickMillis
            if (!changed || waited < pause) {
                delay(pollMillis)
                continue
            }
            val currentFrame = now!!
            if (startFrame == null) startFrame = currentFrame
            val happened = try {
                withTimeout(answerMillis) { decide(what, startFrame, currentFrame, reported, own) }
                    .also { failures = 0 }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: JevError) {
                if (error.fatal || failures >= retryMillis.size) throw error
                delay(retryMillis[failures++])
                continue
            } catch (error: Exception) {
                if (failures >= retryMillis.size) throw error
                delay(retryMillis[failures++])
                continue
            }
            seen = currentFrame
            askedAt = System.nanoTime() / 1_000_000
            pause = minOf(slowMillis, pause * 2)
            if (happened.isNotEmpty()) {
                startFrame = currentFrame
                reported = happened
                own = ""
                pause = quickMillis
                onEvent(this, happened)
                if (!repeat) return
            }
        }
    }

    companion object {
        const val POLL_MILLIS = 1_500L
        const val QUICK_MILLIS = 2_000L
        const val SLOW_MILLIS = 10_000L
        const val ANSWER_MILLIS = 12_000L
        val RETRY_MILLIS = listOf(5_000L, 15_000L, 60_000L)
    }
}
