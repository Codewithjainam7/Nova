package com.nova.adacompanion.network

import android.util.Base64
import com.nova.adacompanion.data.CallListResponse
import com.nova.adacompanion.data.CallRecordDto
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.data.NovaEndpointHelper
import com.nova.adacompanion.data.NovaJson
import com.nova.adacompanion.data.PairDeviceRequest
import com.nova.adacompanion.data.PairDeviceResponse
import com.nova.adacompanion.data.SignalingEnvelope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class NovaSignalingClient {
  private val http = OkHttpClient.Builder()
    .connectTimeout(12, TimeUnit.SECONDS)
    .readTimeout(25, TimeUnit.SECONDS)
    .pingInterval(20, TimeUnit.SECONDS)
    .build()

  private var companionWs: WebSocket? = null
  private var activeCallWs: WebSocket? = null

  private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

  suspend fun pairDevice(
    baseUrl: String,
    pin: String,
    deviceId: String,
    deviceName: String,
    fcmToken: String,
  ): Result<PairDeviceResponse> = withContext(Dispatchers.IO) {
    runCatching {
      val cleanUrl = NovaEndpointHelper.normalizeBaseUrl(baseUrl)
      val payload = NovaJson.encodeToString(
        PairDeviceRequest.serializer(),
        PairDeviceRequest(
          deviceId = deviceId,
          deviceName = deviceName,
          pin = pin,
          fcmToken = fcmToken,
        ),
      )
      val req = Request.Builder()
        .url("$cleanUrl/api/communication/devices/pair")
        .post(payload.toRequestBody(jsonMediaType))
        .build()
      http.newCall(req).execute().use { resp ->
        val raw = resp.body?.string().orEmpty()
        val parsed = NovaJson.decodeFromString(PairDeviceResponse.serializer(), raw)
        if (!resp.isSuccessful || parsed.token.isBlank()) {
          error(parsed.message ?: "Pairing failed (${resp.code})")
        }
        parsed
      }
    }
  }

  suspend fun fetchCallHistory(baseUrl: String, token: String): Result<List<CallRecordDto>> = withContext(Dispatchers.IO) {
    runCatching {
      val cleanUrl = NovaEndpointHelper.normalizeBaseUrl(baseUrl)
      val req = Request.Builder()
        .url("$cleanUrl/api/communication/calls?limit=25")
        .header("Authorization", "Bearer $token")
        .get()
        .build()
      http.newCall(req).execute().use { resp ->
        if (!resp.isSuccessful) error("HTTP ${resp.code}")
        val raw = resp.body?.string().orEmpty()
        NovaJson.decodeFromString(CallListResponse.serializer(), raw).calls
      }
    }
  }

  suspend fun updateFcmToken(baseUrl: String, token: String, deviceId: String, fcmToken: String): Result<Boolean> =
    withContext(Dispatchers.IO) {
      runCatching {
        val cleanUrl = NovaEndpointHelper.normalizeBaseUrl(baseUrl)
        val body = JSONObject().put("fcm_token", fcmToken).toString()
        val req = Request.Builder()
          .url("$cleanUrl/api/communication/devices/$deviceId/fcm-token")
          .header("Authorization", "Bearer $token")
          .post(body.toRequestBody(jsonMediaType))
          .build()
        http.newCall(req).execute().use { it.isSuccessful }
      }
    }

  suspend fun declineCall(baseUrl: String, token: String, callId: String, reason: String = "Declined on Android"): Result<Boolean> =
    withContext(Dispatchers.IO) {
      runCatching {
        val cleanUrl = NovaEndpointHelper.normalizeBaseUrl(baseUrl)
        val body = JSONObject().put("reason", reason).put("acknowledge", true).toString()
        val req = Request.Builder()
          .url("$cleanUrl/api/communication/calls/$callId/decline")
          .header("Authorization", "Bearer $token")
          .post(body.toRequestBody(jsonMediaType))
          .build()
        http.newCall(req).execute().use { it.isSuccessful }
      }
    }

  suspend fun endCallRest(baseUrl: String, token: String, callId: String): Result<Boolean> =
    withContext(Dispatchers.IO) {
      runCatching {
        val cleanUrl = NovaEndpointHelper.normalizeBaseUrl(baseUrl)
        val body = JSONObject().put("ended_by", "android_companion").toString()
        val req = Request.Builder()
          .url("$cleanUrl/api/communication/calls/$callId/end")
          .header("Authorization", "Bearer $token")
          .post(body.toRequestBody(jsonMediaType))
          .build()
        http.newCall(req).execute().use { it.isSuccessful }
      }
    }

  fun connectCompanionSocket(
    baseUrl: String,
    token: String,
    onConnected: () -> Unit,
    onIncomingCall: (IncomingCallSignal) -> Unit,
    onCallUpdate: (CallRecordDto) -> Unit,
    onDisconnected: (String) -> Unit,
  ) {
    disconnectCompanionSocket()
    val wsUrl = NovaEndpointHelper.toWebSocketUrl(baseUrl, "/ws/companion", token)
    val req = Request.Builder()
      .url(wsUrl)
      .header("Authorization", "Bearer $token")
      .build()
    companionWs = http.newWebSocket(
      req,
      object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
          onConnected()
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
          val env = runCatching { NovaJson.decodeFromString(SignalingEnvelope.serializer(), text) }.getOrNull() ?: return
          when (env.type) {
            "companion_connected" -> {
              env.pendingCalls.firstOrNull()?.let { pending ->
                onIncomingCall(
                  IncomingCallSignal(
                    callId = pending.callId,
                    priority = pending.priority,
                    reason = pending.reason,
                    summary = pending.summary,
                    wsPath = "/ws/call/${pending.callId}",
                  )
                )
              }
            }
            "ada_incoming_call" -> {
              if (env.callId.isNotBlank()) {
                onIncomingCall(
                  IncomingCallSignal(
                    callId = env.callId,
                    priority = env.priority,
                    reason = env.reason,
                    summary = env.summary,
                    wsPath = env.wsPath.ifBlank { "/ws/call/${env.callId}" },
                  )
                )
              }
            }
            "ada_call_update" -> {
              env.call?.let(onCallUpdate)
            }
          }
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
          onDisconnected(t.message ?: "WebSocket connection error")
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
          onDisconnected(reason.ifBlank { "Closed ($code)" })
        }
      },
    )
  }

  fun disconnectCompanionSocket() {
    companionWs?.close(1000, "Client closing")
    companionWs = null
  }

  fun openCallSocket(
    baseUrl: String,
    token: String,
    callId: String,
    onEvent: (SignalingEnvelope) -> Unit,
    onClosed: (String) -> Unit,
  ) {
    closeCallSocket()
    val wsUrl = NovaEndpointHelper.toWebSocketUrl(baseUrl, "/ws/call/$callId", token)
    val req = Request.Builder()
      .url(wsUrl)
      .header("Authorization", "Bearer $token")
      .build()
    activeCallWs = http.newWebSocket(
      req,
      object : WebSocketListener() {
        override fun onMessage(webSocket: WebSocket, text: String) {
          val env = runCatching { NovaJson.decodeFromString(SignalingEnvelope.serializer(), text) }.getOrNull() ?: return
          onEvent(env)
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
          onClosed(t.message ?: "Call stream closed")
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
          onClosed(reason.ifBlank { "Call ended ($code)" })
        }
      },
    )
  }

  fun sendCallJson(json: JSONObject): Boolean = activeCallWs?.send(json.toString()) == true

  fun sendAudioChunk(pcmBytes: ByteArray): Boolean {
    val b64 = Base64.encodeToString(pcmBytes, Base64.NO_WRAP)
    return sendCallJson(JSONObject().put("type", "audio_chunk").put("audio_base64", b64))
  }

  fun sendUtteranceEnd(): Boolean = sendCallJson(JSONObject().put("type", "utterance_end"))

  fun sendTextTurn(text: String): Boolean = sendCallJson(JSONObject().put("type", "text_turn").put("text", text))

  fun sendMute(muted: Boolean): Boolean = sendCallJson(JSONObject().put("type", "mute").put("muted", muted))

  fun sendInterrupt(): Boolean = sendCallJson(JSONObject().put("type", "interrupt"))

  fun sendEndCall(): Boolean = sendCallJson(JSONObject().put("type", "end_call"))

  fun sendWebRtcOffer(sdp: String, sdpType: String = "offer"): Boolean =
    sendCallJson(JSONObject().put("type", "webrtc_offer").put("sdp", sdp).put("sdp_type", sdpType))

  fun sendIceCandidate(sdpMid: String?, sdpMLineIndex: Int, candidateSdp: String): Boolean {
    val candObj = JSONObject()
      .put("sdpMid", sdpMid ?: "")
      .put("sdpMLineIndex", sdpMLineIndex)
      .put("candidate", candidateSdp)
    return sendCallJson(JSONObject().put("type", "ice_candidate").put("candidate", candObj))
  }

  fun closeCallSocket() {
    activeCallWs?.close(1000, "Call closed")
    activeCallWs = null
  }
}
