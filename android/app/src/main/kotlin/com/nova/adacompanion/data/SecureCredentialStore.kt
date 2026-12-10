package com.nova.adacompanion.data

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.util.UUID

class SecureCredentialStore(context: Context) {
  private val prefs: SharedPreferences = createPrefs(context.applicationContext)

  private fun createPrefs(ctx: Context): SharedPreferences {
    return runCatching {
      val masterKey = MasterKey.Builder(ctx)
        .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
        .build()
      EncryptedSharedPreferences.create(
        ctx,
        PREFS_FILE,
        masterKey,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
      )
    }.getOrElse {
      ctx.getSharedPreferences(PREFS_FILE, Context.MODE_PRIVATE)
    }
  }

  fun getOrCreateDeviceId(): String {
    val existing = prefs.getString(KEY_DEVICE_ID, null)?.trim()
    if (!existing.isNullOrEmpty()) return existing
    val generated = "android_${UUID.randomUUID().toString().replace("-", "").take(10)}"
    prefs.edit().putString(KEY_DEVICE_ID, generated).apply()
    return generated
  }

  var backendUrl: String
    get() = prefs.getString(KEY_BACKEND_URL, "") ?: ""
    set(value) = prefs.edit().putString(KEY_BACKEND_URL, NovaEndpointHelper.normalizeBaseUrl(value)).apply()

  var sessionToken: String
    get() = prefs.getString(KEY_SESSION_TOKEN, "") ?: ""
    set(value) = prefs.edit().putString(KEY_SESSION_TOKEN, value.trim()).apply()

  var deviceName: String
    get() = prefs.getString(KEY_DEVICE_NAME, android.os.Build.MODEL ?: "Android Phone") ?: "Android Phone"
    set(value) = prefs.edit().putString(KEY_DEVICE_NAME, value.trim()).apply()

  var fcmToken: String
    get() = prefs.getString(KEY_FCM_TOKEN, "") ?: ""
    set(value) = prefs.edit().putString(KEY_FCM_TOKEN, value.trim()).apply()

  fun isPaired(): Boolean = backendUrl.isNotBlank() && sessionToken.isNotBlank()

  fun clearSession() {
    prefs.edit().remove(KEY_SESSION_TOKEN).apply()
  }

  companion object {
    private const val PREFS_FILE = "ada_companion_secure_prefs"
    private const val KEY_DEVICE_ID = "device_id"
    private const val KEY_BACKEND_URL = "backend_url"
    private const val KEY_SESSION_TOKEN = "session_token"
    private const val KEY_DEVICE_NAME = "device_name"
    private const val KEY_FCM_TOKEN = "fcm_token"
  }
}
