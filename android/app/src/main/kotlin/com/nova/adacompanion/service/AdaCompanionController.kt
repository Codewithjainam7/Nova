package com.nova.adacompanion.service

import android.content.Context
import android.content.Intent
import android.media.Ringtone
import android.media.RingtoneManager
import com.nova.adacompanion.audio.CallAudioEngine
import com.nova.adacompanion.data.CallRecordDto
import com.nova.adacompanion.data.IceServerDto
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.data.SecureCredentialStore
import com.nova.adacompanion.data.TranscriptTurnDto
import com.nova.adacompanion.network.NovaSignalingClient
import com.nova.adacompanion.push.CallNotificationHelper
import com.nova.adacompanion.ui.call.IncomingCallActivity
import com.nova.adacompanion.webrtc.WebRtcAudioBridge
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class ActiveCallState(
  val callId: String,
  val priority: String,
  val reason: String,
  val summary: String,
  val status: String = "active",
  val muted: Boolean = false,
  val speakerOn: Boolean = true,
  val isCapturingMic: Boolean = false,
  val webrtcState: String = "idle",
  val transcript: List<TranscriptTurnDto> = emptyList(),
)

data class CompanionUiState(
  val backendUrl: String = "",
  val deviceId: String = "",
  val deviceName: String = "",
  val isPaired: Boolean = false,
  val companionConnected: Boolean = false,
  val fcmConfiguredOnServer: Boolean = false,
  val fcmTokenPresent: Boolean = false,
  val statusBanner: String = "Not paired yet. Enter your NOVA backend URL and 6-digit PIN.",
  val incomingCall: IncomingCallSignal? = null,
  val activeCall: ActiveCallState? = null,
  val callHistory: List<CallRecordDto> = emptyList(),
  val isBusy: Boolean = false,
)

class AdaCompanionController private constructor(context: Context) {
  private val appContext = context.applicationContext
  private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
  val credentials = SecureCredentialStore(appContext)
  val signaling = NovaSignalingClient()
  private var audioEngine: CallAudioEngine? = null
  private var webRtcBridge: WebRtcAudioBridge? = null
  private var activeRingtone: Ringtone? = null
  private var iceServers: List<IceServerDto> = emptyList()

  private val _state = MutableStateFlow(
    CompanionUiState(
      backendUrl = credentials.backendUrl,
      deviceId = credentials.getOrCreateDeviceId(),
      deviceName = credentials.deviceName,
      isPaired = credentials.isPaired(),
      fcmTokenPresent = credentials.fcmToken.isNotBlank(),
      statusBanner = if (credentials.isPaired()) {
        "Paired as ${credentials.getOrCreateDeviceId()}. Ready to connect listener."
      } else {
        "Not paired yet. Enter your NOVA backend URL and 6-digit PIN."
      },
    )
  )
  val state: StateFlow<CompanionUiState> = _state.asStateFlow()

  fun pairWithPin(baseUrl: String, pin: String, deviceNameInput: String) {
    if (baseUrl.isBlank() || pin.isBlank()) {
      _state.update { it.copy(statusBanner = "Backend URL and PIN are required.") }
      return
    }
    _state.update { it.copy(isBusy = true, statusBanner = "Pairing with ADA backend...") }
    scope.launch {
      val devId = credentials.getOrCreateDeviceId()
      val cleanName = deviceNameInput.ifBlank { credentials.deviceName }
      val result = signaling.pairDevice(
        baseUrl = baseUrl,
        pin = pin,
        deviceId = devId,
        deviceName = cleanName,
        fcmToken = credentials.fcmToken,
      )
      result.onSuccess { resp ->
        credentials.backendUrl = baseUrl
        credentials.deviceName = cleanName
        credentials.sessionToken = resp.token
        iceServers = resp.iceServers
        _state.update {
          it.copy(
            backendUrl = credentials.backendUrl,
            deviceId = devId,
            deviceName = cleanName,
            isPaired = true,
            fcmConfiguredOnServer = resp.fcmConfigured,
            isBusy = false,
            statusBanner = if (resp.fcmConfigured) {
              "Paired securely. FCM + WebSocket ready."
            } else {
              "Paired securely via WebSocket (FCM credentials not yet configured on PC)."
            },
          )
        }
        connectCompanionListener()
        refreshCallHistory()
      }.onFailure { err ->
        _state.update {
          it.copy(isBusy = false, statusBanner = "Pairing failed: ${err.message ?: "unknown error"}")
        }
      }
    }
  }

  fun onFcmTokenRefreshed(newToken: String) {
    credentials.fcmToken = newToken
    _state.update { it.copy(fcmTokenPresent = newToken.isNotBlank()) }
    if (credentials.isPaired() && newToken.isNotBlank()) {
      scope.launch {
        signaling.updateFcmToken(
          baseUrl = credentials.backendUrl,
          token = credentials.sessionToken,
          deviceId = credentials.getOrCreateDeviceId(),
          fcmToken = newToken,
        )
      }
    }
  }

  fun connectCompanionListener() {
    if (!credentials.isPaired()) {
      _state.update { it.copy(statusBanner = "Pair device before connecting companion listener.") }
      return
    }
    _state.update { it.copy(statusBanner = "Connecting companion signaling socket...") }
    signaling.connectCompanionSocket(
      baseUrl = credentials.backendUrl,
      token = credentials.sessionToken,
      onConnected = {
        _state.update {
          it.copy(companionConnected = true, statusBanner = "Connected to ADA signaling.")
        }
      },
      onIncomingCall = { signal -> handleIncomingCall(signal, launchUi = true) },
      onCallUpdate = { _ -> refreshCallHistory() },
      onDisconnected = { reason ->
        _state.update {
          it.copy(companionConnected = false, statusBanner = "Companion socket disconnected: $reason")
        }
      },
    )
  }

  fun disconnectCompanionListener() {
    signaling.disconnectCompanionSocket()
    _state.update { it.copy(companionConnected = false, statusBanner = "Companion listener disconnected.") }
  }

  fun handleIncomingCall(signal: IncomingCallSignal, launchUi: Boolean = true) {
    if (_state.value.activeCall?.callId == signal.callId) return
    _state.update { it.copy(incomingCall = signal) }
    startRingtone()
    CallNotificationHelper.showIncomingCallNotification(appContext, signal)
    if (launchUi) {
      val uiIntent = Intent(appContext, IncomingCallActivity::class.java).apply {
        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        putExtra(IncomingCallActivity.EXTRA_CALL_ID, signal.callId)
        putExtra(IncomingCallActivity.EXTRA_PRIORITY, signal.priority)
        putExtra(IncomingCallActivity.EXTRA_REASON, signal.reason)
        putExtra(IncomingCallActivity.EXTRA_SUMMARY, signal.summary)
      }
      runCatching { appContext.startActivity(uiIntent) }
    }
  }

  fun answerCall(signal: IncomingCallSignal) {
    stopRingtone()
    CallNotificationHelper.cancelIncomingCallNotification(appContext)
    if (!credentials.isPaired()) {
      _state.update { it.copy(incomingCall = null, statusBanner = "Cannot answer: device is not paired.") }
      return
    }

    val engine = CallAudioEngine(appContext).apply { enterCallAudioMode(speakerOn = true) }
    audioEngine?.release()
    audioEngine = engine

    _state.update {
      it.copy(
        incomingCall = null,
        activeCall = ActiveCallState(
          callId = signal.callId,
          priority = signal.priority,
          reason = signal.reason,
          summary = signal.summary,
          status = "connecting",
          muted = false,
          speakerOn = true,
        ),
        statusBanner = "Call active with ADA",
      )
    }

    val fgIntent = Intent(appContext, AdaCallForegroundService::class.java).apply {
      putExtra(AdaCallForegroundService.EXTRA_CALL_ID, signal.callId)
      putExtra(AdaCallForegroundService.EXTRA_REASON, signal.reason)
    }
    runCatching { appContext.startForegroundService(fgIntent) }

    signaling.openCallSocket(
      baseUrl = credentials.backendUrl,
      token = credentials.sessionToken,
      callId = signal.callId,
      onEvent = { env ->
        when (env.type) {
          "ada_speech" -> {
            if (env.text.isNotBlank()) {
              _state.update { st ->
                val cur = st.activeCall ?: return@update st
                st.copy(
                  activeCall = cur.copy(
                    status = "active",
                    transcript = cur.transcript + TranscriptTurnDto("assistant", env.text),
                  )
                )
              }
            }
            if (env.audioBase64.isNotBlank()) {
              audioEngine?.playEncodedAudioBase64(env.audioBase64)
            }
          }
          "ada_turn" -> {
            _state.update { st ->
              val cur = st.activeCall ?: return@update st
              val nextList = buildList {
                addAll(cur.transcript)
                if (env.callerText.isNotBlank()) add(TranscriptTurnDto("user", env.callerText))
                if (env.adaText.isNotBlank()) add(TranscriptTurnDto("assistant", env.adaText))
              }
              st.copy(activeCall = cur.copy(status = "active", transcript = nextList))
            }
            if (env.audioBase64.isNotBlank()) {
              audioEngine?.playEncodedAudioBase64(env.audioBase64)
            }
          }
          "webrtc_answer" -> {
            if (env.sdp.isNotBlank()) {
              webRtcBridge?.applyRemoteAnswer(env.sdp, env.sdpType)
            }
          }
          "interrupted" -> {
            audioEngine?.stopPlayback()
          }
          "mute_state" -> {
            audioEngine?.setMuted(env.muted)
            webRtcBridge?.setMuted(env.muted)
            _state.update { st ->
              st.activeCall?.let { cur -> st.copy(activeCall = cur.copy(muted = env.muted)) } ?: st
            }
          }
          "call_ended" -> {
            cleanupActiveCallResources()
            refreshCallHistory()
          }
        }
      },
      onClosed = { _ ->
        cleanupActiveCallResources()
        refreshCallHistory()
      },
    )

    // Attempt WebRTC audio PeerConnection offer in parallel while WS audio channel stays ready
    runCatching {
      val rtc = WebRtcAudioBridge(
        context = appContext,
        onLocalOffer = { sdp, type -> signaling.sendWebRtcOffer(sdp, type) },
        onIceCandidate = { cand -> signaling.sendIceCandidate(cand.sdpMid, cand.sdpMLineIndex, cand.sdp) },
        onStateChange = { peerState ->
          _state.update { st ->
            st.activeCall?.let { cur -> st.copy(activeCall = cur.copy(webrtcState = peerState.name)) } ?: st
          }
        },
      )
      webRtcBridge?.close()
      webRtcBridge = rtc
      rtc.startOffer(iceServers)
    }
  }

  fun declineCall(signal: IncomingCallSignal) {
    stopRingtone()
    CallNotificationHelper.cancelIncomingCallNotification(appContext)
    _state.update { it.copy(incomingCall = null, statusBanner = "Declined ADA call.") }
    if (credentials.isPaired()) {
      scope.launch {
        signaling.declineCall(credentials.backendUrl, credentials.sessionToken, signal.callId)
        refreshCallHistory()
      }
    }
  }

  fun startSpeakingTurn() {
    val active = _state.value.activeCall ?: return
    val engine = audioEngine ?: return
    if (active.muted) {
      toggleMute()
    }
    engine.stopPlayback()
    signaling.sendInterrupt()
    val started = engine.startCapture { chunk -> signaling.sendAudioChunk(chunk) }
    _state.update { st ->
      st.activeCall?.let { cur -> st.copy(activeCall = cur.copy(isCapturingMic = started)) } ?: st
    }
  }

  fun finishSpeakingTurn() {
    audioEngine?.stopCapture()
    signaling.sendUtteranceEnd()
    _state.update { st ->
      st.activeCall?.let { cur -> st.copy(activeCall = cur.copy(isCapturingMic = false)) } ?: st
    }
  }

  fun sendTextDuringCall(text: String) {
    val clean = text.trim()
    if (clean.isEmpty()) return
    signaling.sendTextTurn(clean)
  }

  fun toggleMute() {
    val cur = _state.value.activeCall ?: return
    val nextMute = !cur.muted
    audioEngine?.setMuted(nextMute)
    webRtcBridge?.setMuted(nextMute)
    signaling.sendMute(nextMute)
    _state.update { st ->
      st.activeCall?.let { c -> st.copy(activeCall = c.copy(muted = nextMute, isCapturingMic = if (nextMute) false else c.isCapturingMic)) } ?: st
    }
  }

  fun toggleSpeaker() {
    val cur = _state.value.activeCall ?: return
    val nextSpk = !cur.speakerOn
    audioEngine?.setSpeakerphone(nextSpk)
    _state.update { st ->
      st.activeCall?.let { c -> st.copy(activeCall = c.copy(speakerOn = nextSpk)) } ?: st
    }
  }

  fun interruptAda() {
    audioEngine?.stopPlayback()
    signaling.sendInterrupt()
  }

  fun endActiveCall() {
    val active = _state.value.activeCall
    signaling.sendEndCall()
    if (active != null && credentials.isPaired()) {
      scope.launch {
        signaling.endCallRest(credentials.backendUrl, credentials.sessionToken, active.callId)
        refreshCallHistory()
      }
    }
    cleanupActiveCallResources()
  }

  fun refreshCallHistory() {
    if (!credentials.isPaired()) return
    scope.launch {
      signaling.fetchCallHistory(credentials.backendUrl, credentials.sessionToken)
        .onSuccess { calls -> _state.update { it.copy(callHistory = calls) } }
    }
  }

  private fun cleanupActiveCallResources() {
    stopRingtone()
    signaling.closeCallSocket()
    webRtcBridge?.close()
    webRtcBridge = null
    audioEngine?.release()
    audioEngine = null
    runCatching { appContext.stopService(Intent(appContext, AdaCallForegroundService::class.java)) }
    _state.update { it.copy(activeCall = null, statusBanner = "Call ended.") }
  }

  private fun startRingtone() {
    stopRingtone()
    runCatching {
      val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
      val rt = RingtoneManager.getRingtone(appContext, uri)
      rt?.play()
      activeRingtone = rt
    }
  }

  private fun stopRingtone() {
    runCatching { activeRingtone?.stop() }
    activeRingtone = null
  }

  companion object {
    @Volatile
    private var INSTANCE: AdaCompanionController? = null

    fun get(context: Context): AdaCompanionController {
      return INSTANCE ?: synchronized(this) {
        INSTANCE ?: AdaCompanionController(context).also { INSTANCE = it }
      }
    }
  }
}
