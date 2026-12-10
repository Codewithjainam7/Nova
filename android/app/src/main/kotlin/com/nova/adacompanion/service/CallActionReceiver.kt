package com.nova.adacompanion.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.nova.adacompanion.MainActivity
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.ui.call.IncomingCallActivity

class CallActionReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    val callId = intent.getStringExtra(IncomingCallActivity.EXTRA_CALL_ID).orEmpty()
    if (callId.isBlank()) return
    val signal = IncomingCallSignal(
      callId = callId,
      priority = intent.getStringExtra(IncomingCallActivity.EXTRA_PRIORITY) ?: "high",
      reason = intent.getStringExtra(IncomingCallActivity.EXTRA_REASON) ?: "ADA Call",
      summary = intent.getStringExtra(IncomingCallActivity.EXTRA_SUMMARY) ?: "",
      wsPath = "/ws/call/$callId",
    )
    val controller = AdaCompanionController.get(context.applicationContext)
    when (intent.action) {
      ACTION_ANSWER -> {
        controller.answerCall(signal)
        val openApp = Intent(context, MainActivity::class.java).apply {
          addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        }
        runCatching { context.startActivity(openApp) }
      }
      ACTION_DECLINE -> {
        controller.declineCall(signal)
      }
    }
  }

  companion object {
    const val ACTION_ANSWER = "com.nova.adacompanion.ACTION_ANSWER_CALL"
    const val ACTION_DECLINE = "com.nova.adacompanion.ACTION_DECLINE_CALL"
  }
}
