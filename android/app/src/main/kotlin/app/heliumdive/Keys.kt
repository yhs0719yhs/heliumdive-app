package app.heliumdive

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import app.heliumdive.core.VoiceKey
import app.heliumdive.core.obj
import app.heliumdive.core.parse
import app.heliumdive.core.text
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Keeps the voice key, encrypted with a key that never leaves the phone's key store. */
class Keys(context: Context) {
    private val store = context.getSharedPreferences("voice", Context.MODE_PRIVATE)
    private val jevStore = context.getSharedPreferences("jev", Context.MODE_PRIVATE)

    val present get() = store.contains("key")
    val hasJev get() = jevStore.contains("key")

    fun save(key: VoiceKey) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, secret()) }
        val sealed = cipher.doFinal(obj("service" to key.service, "key" to key.key, "voice" to key.voice).toString().toByteArray())
        store.edit().putString("key", Base64.encodeToString(cipher.iv + sealed, Base64.NO_WRAP)).apply()
    }

    fun load(): VoiceKey? = runCatching {
        val data = Base64.decode(store.getString("key", null)!!, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, secret(), GCMParameterSpec(128, data, 0, 12))
        val json = parse(cipher.doFinal(data, 12, data.size - 12).decodeToString())
        VoiceKey(json.text("service")!!, json.text("key")!!, json.text("voice")!!)
    }.getOrNull()

    fun forget() = store.edit().clear().apply()

    fun saveJev(key: String) {
        val clean = key.trim()
        if (clean.isEmpty()) return forgetJev()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, secret()) }
        val sealed = cipher.doFinal(clean.toByteArray())
        jevStore.edit().putString("key", Base64.encodeToString(cipher.iv + sealed, Base64.NO_WRAP)).apply()
    }

    fun loadJev(): String? = runCatching {
        val data = Base64.decode(jevStore.getString("key", null)!!, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, secret(), GCMParameterSpec(128, data, 0, 12))
        cipher.doFinal(data, 12, data.size - 12).decodeToString().takeIf { it.isNotBlank() }
    }.getOrNull()

    fun forgetJev() = jevStore.edit().clear().apply()

    private fun secret(): SecretKey {
        val keys = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (keys.getKey(NAME, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(
                KeyGenParameterSpec.Builder(NAME, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .build(),
            )
            generateKey()
        }
    }

    private companion object { const val NAME = "voice" }
}
