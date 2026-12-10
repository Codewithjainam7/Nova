package com.nova.adacompanion.service

import android.Manifest
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.content.ContextCompat
import com.nova.adacompanion.push.CallNotificationHelper

class AdaCallForegroundService : Service() {
  override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
    val reason = intent?.getStringExtra(EXTRA_REASON) ?: "Connected to ADA"
    val notification = CallNotificationHelper.buildActiveCallNotification(this, reason)

    val hasMicPerm = ContextCompat.checkSelfPermission(
      this,
      Manifest.permission.RECORD_AUDIO,
    ) == PackageManager.PERMISSION_GRANTED

    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && hasMicPerm) {
      startForeground(
        CallNotificationHelper.NOTIF_ID_ACTIVE,
        notification,
        ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE,
      )
    } else if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE || hasMicPerm) {
      startForeground(CallNotificationHelper.NOTIF_ID_ACTIVE, notification)
    }
    return START_NOT_STICKY
  }

  override fun onBind(intent: Intent?): IBinder? = null

  companion object {
    const val EXTRA_CALL_ID = "extra_call_id"
    const val EXTRA_REASON = "extra_reason"
  }
}
