package com.nova.adacompanion.push

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.service.CallActionReceiver
import com.nova.adacompanion.ui.call.IncomingCallActivity

object CallNotificationHelper {
  const val CHANNEL_INCOMING_CALLS = "ada_incoming_calls"
  const val CHANNEL_ACTIVE_CALL = "ada_active_call"
  const val NOTIF_ID_INCOMING = 7001
  const val NOTIF_ID_ACTIVE = 7002

  fun ensureChannels(context: Context) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
    val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    val incoming = NotificationChannel(
      CHANNEL_INCOMING_CALLS,
      "ADA Priority Incoming Calls",
      NotificationManager.IMPORTANCE_HIGH,
    ).apply {
      description = "High-priority alerts and incoming calls from ADA"
      lockscreenVisibility = Notification.VISIBILITY_PUBLIC
    }
    val active = NotificationChannel(
      CHANNEL_ACTIVE_CALL,
      "ADA Active Voice Call",
      NotificationManager.IMPORTANCE_LOW,
    ).apply {
      description = "Ongoing two-way audio call with ADA"
    }
    nm.createNotificationChannel(incoming)
    nm.createNotificationChannel(active)
  }

  fun showIncomingCallNotification(context: Context, signal: IncomingCallSignal) {
    ensureChannels(context)
    val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

    val fullScreenIntent = Intent(context, IncomingCallActivity::class.java).apply {
      addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
      putExtra(IncomingCallActivity.EXTRA_CALL_ID, signal.callId)
      putExtra(IncomingCallActivity.EXTRA_PRIORITY, signal.priority)
      putExtra(IncomingCallActivity.EXTRA_REASON, signal.reason)
      putExtra(IncomingCallActivity.EXTRA_SUMMARY, signal.summary)
    }
    val fullScreenPi = PendingIntent.getActivity(
      context,
      101,
      fullScreenIntent,
      PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    val answerIntent = Intent(context, CallActionReceiver::class.java).apply {
      action = CallActionReceiver.ACTION_ANSWER
      putExtra(IncomingCallActivity.EXTRA_CALL_ID, signal.callId)
      putExtra(IncomingCallActivity.EXTRA_PRIORITY, signal.priority)
      putExtra(IncomingCallActivity.EXTRA_REASON, signal.reason)
      putExtra(IncomingCallActivity.EXTRA_SUMMARY, signal.summary)
    }
    val answerPi = PendingIntent.getBroadcast(
      context,
      102,
      answerIntent,
      PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    val declineIntent = Intent(context, CallActionReceiver::class.java).apply {
      action = CallActionReceiver.ACTION_DECLINE
      putExtra(IncomingCallActivity.EXTRA_CALL_ID, signal.callId)
      putExtra(IncomingCallActivity.EXTRA_PRIORITY, signal.priority)
      putExtra(IncomingCallActivity.EXTRA_REASON, signal.reason)
      putExtra(IncomingCallActivity.EXTRA_SUMMARY, signal.summary)
    }
    val declinePi = PendingIntent.getBroadcast(
      context,
      103,
      declineIntent,
      PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )

    val notif = NotificationCompat.Builder(context, CHANNEL_INCOMING_CALLS)
      .setSmallIcon(android.R.drawable.sym_call_incoming)
      .setContentTitle("ADA Call (${signal.priority.uppercase()})")
      .setContentText(signal.reason)
      .setPriority(NotificationCompat.PRIORITY_MAX)
      .setCategory(NotificationCompat.CATEGORY_CALL)
      .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
      .setOngoing(true)
      .setAutoCancel(false)
      .setFullScreenIntent(fullScreenPi, true)
      .addAction(android.R.drawable.sym_action_call, "Answer", answerPi)
      .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Decline", declinePi)
      .build()

    nm.notify(NOTIF_ID_INCOMING, notif)
  }

  fun cancelIncomingCallNotification(context: Context) {
    val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
    nm.cancel(NOTIF_ID_INCOMING)
  }

  fun buildActiveCallNotification(context: Context, reason: String): Notification {
    ensureChannels(context)
    return NotificationCompat.Builder(context, CHANNEL_ACTIVE_CALL)
      .setSmallIcon(android.R.drawable.stat_sys_phone_call)
      .setContentTitle("ADA Voice Session Active")
      .setContentText(reason)
      .setOngoing(true)
      .build()
  }
}
