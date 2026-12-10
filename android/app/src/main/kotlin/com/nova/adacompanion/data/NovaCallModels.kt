package com.nova.adacompanion.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

val NovaJson: Json = Json {
  ignoreUnknownKeys = true
  encodeDefaults = true
}

@Serializable
data class IceServerDto(
  val urls: List<String> = emptyList(),
  val username: String? = null,
  val credential: String? = null,
)

@Serializable
data class PairDeviceRequest(
  @SerialName("device_id") val deviceId: String,
  @SerialName("device_name") val deviceName: String,
  val pin: String,
  @SerialName("fcm_token") val fcmToken: String = "",
  @SerialName("app_version") val appVersion: String = "1.0.0",
  val capabilities: List<String> = listOf("ws_audio", "webrtc"),
)

@Serializable
data class CompanionDeviceDto(
  @SerialName("device_id") val deviceId: String = "",
  @SerialName("device_name") val deviceName: String = "",
  val platform: String = "android",
  @SerialName("app_version") val appVersion: String = "1.0.0",
  @SerialName("has_fcm_token") val hasFcmToken: Boolean = false,
  @SerialName("ws_connected") val wsConnected: Boolean = false,
)

@Serializable
data class PairDeviceResponse(
  val status: String = "",
  val token: String = "",
  @SerialName("expires_in") val expiresIn: Long = 0,
  @SerialName("ice_servers") val iceServers: List<IceServerDto> = emptyList(),
  @SerialName("fcm_configured") val fcmConfigured: Boolean = false,
  val device: CompanionDeviceDto? = null,
  val message: String? = null,
)

@Serializable
data class TranscriptTurnDto(
  val role: String = "assistant",
  val text: String = "",
)

@Serializable
data class CallRecordDto(
  @SerialName("call_id") val callId: String = "",
  @SerialName("event_id") val eventId: String? = null,
  @SerialName("mission_id") val missionId: String? = null,
  val priority: String = "high",
  val reason: String = "",
  val summary: String = "",
  val status: String = "ringing",
  @SerialName("outcome_summary") val outcomeSummary: String = "",
  val muted: Boolean = false,
  @SerialName("interrupted_count") val interruptedCount: Int = 0,
  @SerialName("webrtc_connected") val webrtcConnected: Boolean = false,
  val transcript: List<TranscriptTurnDto> = emptyList(),
  @SerialName("created_at") val createdAt: String = "",
  @SerialName("answered_at") val answeredAt: String? = null,
  @SerialName("ended_at") val endedAt: String? = null,
)

@Serializable
data class CallListResponse(
  val calls: List<CallRecordDto> = emptyList(),
)

@Serializable
data class IncomingCallSignal(
  @SerialName("call_id") val callId: String,
  val priority: String = "high",
  val reason: String = "ADA priority call",
  val summary: String = "",
  @SerialName("ws_path") val wsPath: String = "",
)

@Serializable
data class SignalingEnvelope(
  val type: String = "",
  @SerialName("call_id") val callId: String = "",
  val priority: String = "high",
  val reason: String = "",
  val summary: String = "",
  @SerialName("ws_path") val wsPath: String = "",
  val text: String = "",
  @SerialName("caller_text") val callerText: String = "",
  @SerialName("ada_text") val adaText: String = "",
  @SerialName("audio_base64") val audioBase64: String = "",
  val muted: Boolean = false,
  val sdp: String = "",
  @SerialName("sdp_type") val sdpType: String = "answer",
  @SerialName("pending_calls") val pendingCalls: List<CallRecordDto> = emptyList(),
  val call: CallRecordDto? = null,
  val message: String = "",
  val payload: JsonObject? = null,
)

object NovaEndpointHelper {
  fun normalizeBaseUrl(rawUrl: String): String {
    val trimmed = rawUrl.trim().trimEnd('/')
    return when {
      trimmed.startsWith("http://") || trimmed.startsWith("https://") -> trimmed
      trimmed.isBlank() -> ""
      else -> "http://$trimmed"
    }
  }

  fun toWebSocketUrl(baseUrl: String, path: String, token: String): String {
    val cleanBase = normalizeBaseUrl(baseUrl)
    val wsBase = when {
      cleanBase.startsWith("https://") -> "wss://" + cleanBase.removePrefix("https://")
      cleanBase.startsWith("http://") -> "ws://" + cleanBase.removePrefix("http://")
      else -> "ws://$cleanBase"
    }
    val cleanPath = if (path.startsWith("/")) path else "/$path"
    val sep = if (cleanPath.contains("?")) "&" else "?"
    return "$wsBase$cleanPath${sep}token=$token"
  }
}
