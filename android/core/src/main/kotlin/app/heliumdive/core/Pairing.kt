package app.heliumdive.core

import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECPoint
import java.security.spec.ECPublicKeySpec
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

class PairingError(message: String) : Exception(message)

class VoiceKey(val service: String, val key: String, val voice: String)

/**
 * The way without a common network; see [ShortPairing] for the short one. The phone's half of heliumdive/pairing.py: a key pair for one use. Only this object can open the
 * token that the PC makes for [code], and it forgets how after three minutes or after one success.
 */
class Pairing(private val now: () -> Long = System::currentTimeMillis) {
    private val made = now() / 1000
    private var private: PrivateKey?
    private val curve: ECPublicKey
    private val raw: ByteArray

    init {
        val pair = KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
        private = pair.private
        curve = pair.public as ECPublicKey
        val time = ByteArray(4) { (made shr (24 - 8 * it)).toByte() }
        raw = time + byteArrayOf(if (curve.w.affineY.testBit(0)) 3 else 2) + bytes(curve.w.affineX)
    }

    val code: String get() = CODE + Base64.getUrlEncoder().withoutPadding().encodeToString(raw)

    /** Shown on both devices, to notice somebody who puts another code in between. */
    val number: String get() {
        val hash = MessageDigest.getInstance("SHA-256").digest("HeliumDive check".toByteArray() + raw)
        val digits = BigInteger(1, hash.copyOf(8)).mod(BigInteger.valueOf(1_000_000_000)).toString().padStart(9, '0')
        return digits.chunked(3).joinToString(" ")
    }

    val secondsLeft: Long get() = if (private == null) 0 else (made + SECONDS - now() / 1000).coerceIn(0, SECONDS)

    fun open(text: String): VoiceKey {
        val mine = private
        if (mine == null || secondsLeft <= 0) {
            forget()
            throw PairingError("3분이 지났습니다. 새 코드를 만들어 다시 보내 주세요.")
        }
        val found = TOKEN.find(text) ?: throw PairingError("PC에서 만든 토큰을 그대로 붙여 넣어 주세요. HD1T.로 시작합니다.")
        val plain = try {
            val data = Base64.getUrlDecoder().decode(found.groupValues[1])
            val theirs = data.copyOfRange(0, 65)
            val shared = KeyAgreement.getInstance("ECDH").run {
                init(mine)
                doPhase(publicKey(theirs), true)
                generateSecret()
            }
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.DECRYPT_MODE, SecretKeySpec(hkdf(shared, raw + theirs), "AES"), GCMParameterSpec(128, data, 65, 12))
                updateAAD(raw + theirs)
                doFinal(data, 77, data.size - 77)
            }
        } catch (_: Exception) {
            throw PairingError("이 폰의 지금 코드로 만든 토큰이 아니거나 일부가 빠졌습니다.")
        }
        val message = parse(String(plain, Charsets.UTF_8))
        val key = message.text("key")
        if (key.isNullOrBlank()) throw PairingError("토큰에 음성 키가 없습니다.")
        forget()
        return VoiceKey(message.text("service") ?: "gemini", key, message.text("voice") ?: "Kore")
    }

    fun forget() {
        private = null
    }

    private fun publicKey(point: ByteArray): ECPublicKey {
        require(point[0] == 4.toByte())
        val x = BigInteger(1, point.copyOfRange(1, 33))
        val y = BigInteger(1, point.copyOfRange(33, 65))
        // A point that is not on the curve could give our private key away bit by bit.
        val p = (curve.params.curve.field as java.security.spec.ECFieldFp).p
        val right = x.pow(3).add(curve.params.curve.a.multiply(x)).add(curve.params.curve.b).mod(p)
        require(x < p && y < p && y.pow(2).mod(p) == right)
        return KeyFactory.getInstance("EC").generatePublic(ECPublicKeySpec(ECPoint(x, y), curve.params)) as ECPublicKey
    }

    private fun hkdf(secret: ByteArray, salt: ByteArray): ByteArray {
        fun hmac(key: ByteArray, data: ByteArray) =
            Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(data) }
        return hmac(hmac(salt, secret), "HeliumDive voice key 1".toByteArray() + 1)
    }

    private fun bytes(number: BigInteger): ByteArray {
        val all = number.toByteArray()
        return if (all.size >= 32) all.copyOfRange(all.size - 32, all.size) else ByteArray(32 - all.size) + all
    }

    companion object {
        const val SECONDS = 180L
        private const val CODE = "HD1R."
        private val TOKEN = Regex("HD1T\\.([A-Za-z0-9_-]{120,4000})")
    }
}
