package com.nova.adacompanion.push

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.service.AdaCompanionController

class AdaFirebaseMessagingService : FirebaseMessagingService() {

  override fun onNewToken(token: String) {
    super.onNewToken(token)
    AdaCompanionController.get(applicationContext).onFcmTokenRefreshed(token)
  }

  override fun onMessageReceived(message: RemoteMessage) {
    super.onMessageReceived(message)
    val data = message.data
    val msgType = data["type"] ?: return
    if (msgType == "ada_incoming_call") {
      val callId = data["call_id"].orEmpty()
      if (callId.isBlank()) return
      val signal = IncomingCallSignal(
        callId = callId,
        priority = data["priority"] ?: "high",
        reason = data["reason"] ?: "ADA priority alert",
        summary = data["summary"] ?: "",
        wsPath = data["ws_path"] ?: "/ws/call/$callId",
      )
      AdaCompanionController.get(applicationContext).handleIncomingCall(signal, launchUi = true)
    }
  }
}
