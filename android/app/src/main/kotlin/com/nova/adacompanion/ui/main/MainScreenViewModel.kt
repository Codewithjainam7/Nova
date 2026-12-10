package com.nova.adacompanion.ui.main

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.service.AdaCompanionController
import com.nova.adacompanion.service.CompanionUiState
import kotlinx.coroutines.flow.StateFlow

class MainScreenViewModel(application: Application) : AndroidViewModel(application) {
  private val controller = AdaCompanionController.get(application.applicationContext)
  val uiState: StateFlow<CompanionUiState> = controller.state

  fun pairWithPin(baseUrl: String, pin: String, deviceName: String) {
    controller.pairWithPin(baseUrl, pin, deviceName)
  }

  fun connectListener() {
    controller.connectCompanionListener()
  }

  fun disconnectListener() {
    controller.disconnectCompanionListener()
  }

  fun refreshHistory() {
    controller.refreshCallHistory()
  }

  fun answerIncoming(signal: IncomingCallSignal) {
    controller.answerCall(signal)
  }

  fun declineIncoming(signal: IncomingCallSignal) {
    controller.declineCall(signal)
  }

  fun toggleVoiceCapture(currentlyCapturing: Boolean) {
    if (currentlyCapturing) {
      controller.finishSpeakingTurn()
    } else {
      controller.startSpeakingTurn()
    }
  }

  fun sendTextTurn(text: String) {
    controller.sendTextDuringCall(text)
  }

  fun toggleMute() {
    controller.toggleMute()
  }

  fun toggleSpeaker() {
    controller.toggleSpeaker()
  }

  fun interruptAda() {
    controller.interruptAda()
  }

  fun endActiveCall() {
    controller.endActiveCall()
  }
}
