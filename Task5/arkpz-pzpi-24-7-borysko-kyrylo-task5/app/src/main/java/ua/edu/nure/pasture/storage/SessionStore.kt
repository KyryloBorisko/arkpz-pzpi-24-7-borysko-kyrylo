package ua.edu.nure.pasture.storage

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

class SavedSession(val bearer: String, val deadline: Long, val userId: String? = null, val displayName: String? = null)
interface SessionStore {
    fun address(): String
    fun changeAddress(origin: String)
    fun read(origin: String): SavedSession?
    fun write(origin: String, session: SavedSession)
    fun clear()
}

class KeystoreSessionStore(context: Context) : SessionStore {
    private val preferences = context.getSharedPreferences("pasture_session", Context.MODE_PRIVATE)
    private val alias = "pasture_session_v1"

    override fun address() = preferences.getString("origin", "").orEmpty()
    override fun changeAddress(origin: String) {
        check(preferences.edit().putString("origin", origin).remove("session").commit())
    }
    override fun clear() { check(preferences.edit().remove("session").commit()) }

    private fun key(create: Boolean): SecretKey? {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey(alias, null) as? SecretKey ?: if (create) {
            KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
                init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build())
            }.generateKey()
        } else null
    }

    override fun read(origin: String): SavedSession? {
        val stored = preferences.getString("session", null) ?: return null
        return try {
            val bytes = Base64.decode(stored, Base64.NO_WRAP)
            val secret = checkNotNull(key(false))
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, secret, GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
            cipher.updateAAD(origin.toByteArray())
            val fields = JSONObject(cipher.doFinal(bytes, 12, bytes.size - 12).decodeToString())
            SavedSession(fields.getString("bearer"), fields.getLong("deadline"),
                fields.optString("userId").takeIf(String::isNotBlank), fields.optString("displayName").takeIf(String::isNotBlank))
        } catch (_: Exception) {
            clear()
            null
        }
    }

    override fun write(origin: String, session: SavedSession) {
        check(address() == origin)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, checkNotNull(key(true)))
        cipher.updateAAD(origin.toByteArray())
        val data = JSONObject().put("bearer", session.bearer).put("deadline", session.deadline)
        data.put("userId", session.userId).put("displayName", session.displayName)
        val encrypted = cipher.iv + cipher.doFinal(data.toString().toByteArray())
        check(preferences.edit().putString("session", Base64.encodeToString(encrypted, Base64.NO_WRAP)).commit())
    }
}
