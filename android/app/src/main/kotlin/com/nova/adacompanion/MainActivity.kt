package com.nova.adacompanion

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import com.google.firebase.messaging.FirebaseMessaging
import com.nova.adacompanion.push.CallNotificationHelper
import com.nova.adacompanion.service.AdaCompanionController
import com.nova.adacompanion.ui.theme.ADACompanionTheme

class MainActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    CallNotificationHelper.ensureChannels(this)
    val controller = AdaCompanionController.get(applicationContext)

    // Safely query FCM token when google-services.json has been configured by the user
    runCatching {
      FirebaseMessaging.getInstance().token.addOnSuccessListener { token ->
        if (!token.isNullOrBlank()) {
          controller.onFcmTokenRefreshed(token)
        }
      }
    }

    if (controller.credentials.isPaired()) {
      controller.connectCompanionListener()
      controller.refreshCallHistory()
    }

    enableEdgeToEdge()
    setContent {
      ADACompanionTheme {
        Surface(
          modifier = Modifier.fillMaxSize(),
          color = MaterialTheme.colorScheme.background,
        ) {
          MainNavigation()
        }
      }
    }
  }
}
