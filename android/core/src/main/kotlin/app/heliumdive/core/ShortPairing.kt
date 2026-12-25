package app.heliumdive.core

import java.io.IOException
import java.io.InputStream
import java.math.BigInteger
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlin.concurrent.thread

/**
 * The phone's half of heliumdive/shortpairing.py, where the exchange is described. Shows six digits
 * and waits for a PC in the same network that knows them. Ends after three minutes, after
 * one success or after five wrong guesses, whichever is first.
 *
 * [onKey] has to keep the key before it returns. [onEnd] gets a reason when it ends without a key.
 * Both are called on a thread of this object.
 */
class ShortPairing(
    port: Int = PORT,
    private val now: () -> Long = System::currentTimeMillis,
    private val onKey: (VoiceKey) -> Unit,
    private val onEnd: (String) -> Unit,
) : AutoCloseable {
    private val end = now() + Pairing.SECONDS * 1000
    private val random = SecureRandom()
    private val server: ServerSocket
    private val calls: DatagramSocket
    /** Lets a PC that reaches this phone in two ways notice it, and not spend two guesses. */
    private val id = text(ByteArray(12).also(random::nextBytes))
    private var wrong = 0
    @Volatile private var closed = false

    val code: String = random.nextInt(1_000_000).toString().padStart(6, '0')
    val port: Int
    val secondsLeft: Long get() = if (closed) 0 else ((end - now() + 999) / 1000).coerceIn(0, Pairing.SECONDS)

    init {
        server = try {
            ServerSocket().apply { reuseAddress = true; bind(InetSocketAddress(port)) }
        } catch (problem: IOException) {
            throw PairingError("이 폰에서 연결을 열지 못했습니다. '긴 코드로 하기'를 쓰세요.")
        }
        this.port = server.localPort
        calls = try {
            DatagramSocket(server.localPort)
        } catch (problem: IOException) {
            server.close()
            throw PairingError("이 폰에서 연결을 열지 못했습니다. '긴 코드로 하기'를 쓰세요.")
        }
        thread(isDaemon = true, name = "pairing calls") { answerCalls() }
        thread(isDaemon = true, name = "pairing") { answerPcs() }
    }

    /** Tells a PC that looks for a phone that one is here. It says nothing about the digits. */
    private fun answerCalls() {
        val packet = DatagramPacket(ByteArray(64), 64)
        while (!closed) {
            try {
                packet.length = 64
                calls.receive(packet)
                if (secondsLeft > 0 && String(packet.data, 0, packet.length, Charsets.UTF_8) == ASK) {
                    calls.send(DatagramPacket(ANSWER, ANSWER.size, packet.socketAddress))
                }
            } catch (_: IOException) {
                if (calls.isClosed) return
            }
        }
    }

    /** One PC at a time, so that the wrong guesses are counted one after the other. */
    private fun answerPcs() {
        while (!closed) {
            val pc = try {
                server.accept()
            } catch (_: IOException) {
                if (server.isClosed) return else continue
            }
            val key = try {
                pc.use { talk(it) }
            } catch (_: Exception) {
                false // it went away, or does not speak this
            }
            if (key) return close()
            if (wrong >= GUESSES && !closed) {
                close()
                onEnd("번호가 여러 번 틀려서 닫았습니다. 새 번호를 받아 주세요.")
            }
        }
    }

    private fun talk(pc: Socket): Boolean {
        if (secondsLeft <= 0) return false
        val until = System.nanoTime() + TALK * 1_000_000L
        val from = pc.getInputStream().buffered()
        fun hear() = parse(line(from, pc, until))
        fun tell(vararg fields: Pair<String, Any?>) = pc.getOutputStream().run {
            write((obj(*fields).toString() + "\n").toByteArray())
            flush()
        }

        val a = bytes(hear().text("a"))
        val theirs = BigInteger(1, a)
        require(a.size == SIZE && theirs > BigInteger.ONE && theirs < P - BigInteger.ONE)
        val secret = BigInteger(256, random).setBit(255)
        val b = fixed(generator(code).modPow(secret, P))
        tell("b" to text(b), "id" to id)
        val (pcProof, phoneProof, lock) = keys(theirs.modPow(secret, P), a, b)
        val proof = bytes(hear().text("proof"))
        if (!MessageDigest.isEqual(proof, pcProof)) {
            wrong++
            tell("error" to "code")
            return false
        }
        tell("proof" to text(phoneProof))
        val sealed = bytes(hear().text("key"))
        val plain = Cipher.getInstance("AES/GCM/NoPadding").run {
            init(Cipher.DECRYPT_MODE, SecretKeySpec(lock, "AES"), GCMParameterSpec(128, sealed, 0, 12))
            updateAAD(a + b)
            doFinal(sealed, 12, sealed.size - 12)
        }
        val message = parse(String(plain, Charsets.UTF_8))
        val key = message.text("key")
        require(!key.isNullOrBlank())
        // Cancelled in the meantime: then the user does not want it any more.
        if (closed) return false
        onKey(VoiceKey(message.text("service") ?: "gemini", key, message.text("voice") ?: "Kore"))
        runCatching { tell("ok" to true) }
        return true
    }

    private fun line(from: InputStream, pc: Socket, until: Long): String {
        val line = java.io.ByteArrayOutputStream()
        while (true) {
            val left = (until - System.nanoTime()) / 1_000_000
            if (left <= 0) throw IOException("too slow")
            pc.soTimeout = left.toInt().coerceAtLeast(1)
            val byte = from.read()
            if (byte < 0) throw IOException("it hung up")
            if (byte == '\n'.code) return line.toString("UTF-8")
            if (line.size() >= 8192) throw IOException("too long")
            line.write(byte)
        }
    }

    override fun close() {
        closed = true
        server.close()
        calls.close()
    }

    companion object {
        const val PORT = 47821
        const val GUESSES = 5
        private const val TALK = 12_000L // milliseconds for one PC
        private const val SIZE = 256
        private const val ASK = "HeliumDive phone?"
        private val ANSWER = "HeliumDive phone 1".toByteArray()
        private val P = BigInteger(
            "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74020BBEA63B139B22514A08798E3404DD" +
                "EF9519B3CD3A431B302B0A6DF25F14374FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED" +
                "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF0598DA48361C55D39A69163FA8FD24CF5F" +
                "83655D23DCA3AD961C62F356208552BB9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B" +
                "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF6955817183995497CEA956AE515D2261898FA0510" +
                "15728E5A8AACAA68FFFFFFFFFFFFFFFF",
            16,
        )

        private fun sha(data: ByteArray) = MessageDigest.getInstance("SHA-256").digest(data)
        private fun hmac(key: ByteArray, data: ByteArray) =
            Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(data) }
        private fun text(data: ByteArray) = Base64.getEncoder().encodeToString(data)
        private fun bytes(text: String?) = Base64.getDecoder().decode(text ?: throw IOException("not what was expected"))

        private fun fixed(number: BigInteger): ByteArray {
            val all = number.toByteArray()
            return if (all.size >= SIZE) all.copyOfRange(all.size - SIZE, all.size) else ByteArray(SIZE - all.size) + all
        }

        private fun generator(code: String): BigInteger {
            val wide = (0 until 9).map { sha("HeliumDive digits 1|$code".toByteArray() + it.toByte()) }.reduce(ByteArray::plus)
            return BigInteger(1, wide).mod(P).modPow(BigInteger.valueOf(2), P)
        }

        /** The PC's proof, the phone's proof and the key for the message. */
        private fun keys(shared: BigInteger, a: ByteArray, b: ByteArray): Triple<ByteArray, ByteArray, ByteArray> {
            val first = hmac(sha(a + b), fixed(shared))
            val info = "HeliumDive digits 1".toByteArray()
            val one = hmac(first, info + 1)
            val two = hmac(first, one + info + 2)
            val three = hmac(first, two + info + 3)
            return Triple(hmac(one, "PC".toByteArray() + a + b), hmac(two, "phone".toByteArray() + a + b), three)
        }
    }
}
