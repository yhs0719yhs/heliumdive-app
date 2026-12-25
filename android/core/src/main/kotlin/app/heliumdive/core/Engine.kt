package app.heliumdive.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** What the engine needs from the device. */
interface Phone {
    suspend fun capture(): ByteArray
    /** The same while the user goes on using the phone: our own windows stay visible, and are covered in the picture. */
    suspend fun watch(): ByteArray = capture()
    /** What is at this place (0-999), or what has the focus. */
    suspend fun target(x: Int?, y: Int?): Target
    /** Throws when Android did not carry it out. */
    suspend fun perform(step: Step)
    /** Waits until nothing moves any more. Returns whether anything moved, and whether it has come to rest. */
    suspend fun settle(): Pair<Boolean, Boolean>
    /** Whether an app with exactly this name is installed. */
    suspend fun has(app: String): Boolean
}

private class Interrupted : Exception()
private class Declined : Exception()

/** Carries out the model's steps, each one after its own safety check. Use from one thread. */
class Engine(private val phone: Phone) {
    var confirm: suspend (reason: String, step: Step) -> Boolean = { _, _ -> false }
    var sendScreen: suspend (note: String, image: ByteArray) -> Unit = { _, _ -> }
    var finish: (String) -> Boolean = { false }
    var verifyDone: (suspend (request: String, claim: String, before: ByteArray?, after: ByteArray) -> Boolean)? = null
    var requestText: String = ""
    var onStep: (Step) -> Unit = {}
    var onPause: (Boolean) -> Unit = {}

    @Volatile var active = false
        private set
    private val lock = Mutex()
    private var finished = false
    private var asking = false
    private var stale = false // the user has touched the screen since the last screenshot
    private var lastScreen: ByteArray? = null
    private var userAt = 0L
    private val holds = mutableSetOf<String>()
    private val held get() = holds.isNotEmpty()

    suspend fun begin(): ByteArray {
        active = true
        finished = false
        return capture()
    }

    fun stop() {
        active = false
    }

    /** Waits until a step that was under way when [stop] was called is over. */
    suspend fun stopped() = lock.withLock { }

    /** The user touched the screen outside of our own windows. */
    fun touched() {
        if (!active || asking) return
        userAt = now()
        stale = true
    }

    /** Pauses while the user may be saying "stop", or is writing to us. */
    fun hold(on: Boolean, who: String) {
        if (on) holds += who else holds -= who
    }

    suspend fun capture(): ByteArray {
        stale = false
        return phone.capture().also { lastScreen = it }
    }

    data class QuickOutcome(val done: String? = null, val stopped: String? = null, val fallbackImage: ByteArray? = null)

    /** Runs one Jev-planned step through the full safety gate and verifies completion. */
    suspend fun quickStep(step: Step, done: String): QuickOutcome = lock.withLock {
        if (!active) return@withLock QuickOutcome(stopped = STOPPED)
        if (stale) return@withLock QuickOutcome()
        val beforeImage = lastScreen
        val asked = try {
            one(step)
        } catch (_: Interrupted) {
            waitForUser()
            return@withLock QuickOutcome(stopped = "직접 조작하셔서 멈췄습니다.")
        } catch (reason: Blocked) {
            return@withLock QuickOutcome(stopped = "실행하지 않았습니다: ${reason.message}")
        } catch (_: Declined) {
            return@withLock QuickOutcome(stopped = "하지 않기로 하셨습니다.")
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (problem: Exception) {
            return@withLock QuickOutcome(stopped = "실행하지 못했습니다: ${problem.message ?: problem.javaClass.simpleName}")
        }
        if (!active) return@withLock QuickOutcome(stopped = STOPPED)
        val (moved, still) = phone.settle()
        if (!active) return@withLock QuickOutcome(stopped = STOPPED)
        val afterImage = capture()
        if (!active) return@withLock QuickOutcome(stopped = STOPPED)
        val verifier = verifyDone
        if (moved && still && !asked && !stale && !held && verifier != null) {
            val verified = runCatching { verifier(requestText, done, beforeImage, afterImage) }.getOrDefault(false)
            if (verified && active && !stale && !held) {
                finished = true
                return@withLock QuickOutcome(done = done)
            }
        }
        QuickOutcome(fallbackImage = afterImage)
    }

    suspend fun look(): String = lock.withLock {
        if (!active) STOPPED else if (finished) FINISHED else answer("Here is the screen.")
    }

    /** [done] is what the user is told when these steps complete the request. */
    suspend fun act(steps: List<Step>, done: String): String = lock.withLock { carryOut(steps, done) }

    private suspend fun carryOut(steps: List<Step>, done: String): String {
        if (!active) return STOPPED
        if (finished) return FINISHED
        if (stale) {
            waitForUser()
            return answer("Nothing was done, because the user has used the phone meanwhile. Look at the new screen first.")
        }
        var note = "All steps were done."
        var complete = false
        var asked = false
        var opened = false
        val beforeImage = lastScreen
        for ((index, step) in steps.withIndex()) {
            val number = index + 1
            try {
                if (opened && step.x != null) throw Blocked("the app has opened, but its window was not shown yet.")
                asked = one(step) || asked
                if (step.action == "open_app") {
                    opened = true
                    phone.settle()
                }
                complete = number == steps.size
                continue
            } catch (_: Interrupted) {
                waitForUser()
                note = "Step $number was interrupted because the user touched the phone. The screen may have changed, check it before going on."
            } catch (reason: Blocked) {
                note = "Step $number was refused: ${reason.message}"
            } catch (_: Declined) {
                note = "Step $number was declined by the user. Do not try it again in any way. Finish, or ask what they want instead."
            } catch (problem: CancellationException) {
                throw problem
            } catch (problem: Exception) {
                note = "Step $number failed: ${problem.message ?: problem.javaClass.simpleName}"
            }
            break
        }
        if (!active) return STOPPED
        val (moved, still) = phone.settle()
        if (!active) return STOPPED
        val reacted = moved || opened
        if (complete && !reacted) note = "All steps were done, but nothing on the screen has changed."
        val verifier = verifyDone
        // Never trust `done` blindly: check the after-screenshot with the verifier first.
        if (complete && done.isNotEmpty() && reacted && still && !asked && !stale && !held && verifier != null) {
            val afterImage = capture()
            if (!active) return STOPPED
            val verified = runCatching { verifier(requestText, done, beforeImage, afterImage) }.getOrDefault(false)
            if (verified && active && !stale && !held && finish(done)) {
                finished = true
                return FINISHED
            }
            return sendCaptured(note, afterImage)
        }
        return answer(note)
    }

    private suspend fun sendCaptured(note: String, image: ByteArray): String {
        if (!active) return STOPPED
        sendScreen("[screen] $note", image)
        return "$note The new screenshot is in the newest [screen] message."
    }

    private suspend fun answer(note: String): String = sendCaptured(note, capture())

    /** Returns whether the user was asked. */
    private suspend fun one(step: Step): Boolean {
        goOn()
        if (step.action == "type" && step.x != null) {
            // Focus first, so that the check sees the field that will receive the text.
            val asked = one(step.with(action = "tap", enter = false, risky = false))
            phone.settle()
            return one(step.with(x = null, y = null)) || asked
        }
        if (step.action == "type" && step.enter) {
            // Ask about Enter once the text can be read on the screen.
            val asked = one(step.with(enter = false, risky = false))
            return one(Step("key", text = "enter", risky = step.risky, why = step.why)) || asked
        }
        onStep(step)
        if (step.action == "wait") {
            repeat((step.seconds * 10).toInt()) {
                goOn()
                delay(100)
            }
            return false
        }
        val target = if (step.action == "open_app") Target() else phone.target(step.x, step.y)
        goOn() // the lookup can take a moment
        val reason = Safety.review(step, target)
        if (reason != null) ask(reason, step, target)
        goOn()
        phone.perform(step)
        return reason != null
    }

    private suspend fun ask(reason: String, step: Step, seen: Target) {
        asking = true
        val allowed = try {
            confirm(reason, step).also { delay(300) } // the question is closing
        } finally {
            asking = false
        }
        if (!active) throw Interrupted()
        if (!allowed) throw Declined()
        if (step.action == "open_app") return
        check(phone.target(step.x, step.y) == seen) { "the screen changed while the user was deciding, nothing was done" }
    }

    private suspend fun goOn() {
        while (held && active) delay(50)
        if (!active || stale) throw Interrupted()
    }

    private suspend fun waitForUser() {
        if (!active) return
        onPause(true)
        while (active && (held || now() - userAt < IDLE_AFTER_USER)) delay(100)
        if (active) onPause(false)
    }

    private fun now() = System.nanoTime() / 1_000_000

    companion object {
        const val STOPPED = "The user has stopped this request. Do nothing more and finish without a comment."
        const val FINISHED = "The request is complete and the user was told. Finish without a comment."
        const val IDLE_AFTER_USER = 2000
        private val OPEN = Regex("^\\s*(.{1,30}?)\\s*(앱|어플)?\\s*(좀\\s*)?(열어|켜|실행해|띄워|실행)\\s*(줘|주세요|봐|줄래)?\\s*[.!?~]*\\s*$")

        /** The app to open when the request is nothing but that, or null. */
        fun appToOpen(request: String): String? =
            OPEN.matchEntire(request)?.groupValues?.get(1)?.replace(Regex("\\s*(앱|어플)?[을를]?$"), "")?.trim()?.takeIf { it.isNotEmpty() }
    }
}
