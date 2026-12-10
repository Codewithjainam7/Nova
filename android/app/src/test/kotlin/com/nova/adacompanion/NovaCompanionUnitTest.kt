package com.nova.adacompanion

import com.nova.adacompanion.data.NovaEndpointHelper
import com.nova.adacompanion.data.NovaJson
import com.nova.adacompanion.data.PairDeviceResponse
import com.nova.adacompanion.data.SignalingEnvelope
import junit.framework.TestCase.assertEquals
import junit.framework.TestCase.assertTrue
import org.junit.Test

class NovaCompanionUnitTest {
  @Test
  fun endpointHelper_buildsAuthenticatedWebSocketUrls() {
    assertEquals(
      "wss://demo.trycloudflare.com/ws/call/call_123?token=tok_abc",
      NovaEndpointHelper.toWebSocketUrl("https://demo.trycloudflare.com/", "/ws/call/call_123", "tok_abc"),
    )
    assertEquals(
      "ws://192.168.0.104:8000/ws/companion?token=tok_abc",
      NovaEndpointHelper.toWebSocketUrl("192.168.0.104:8000", "/ws/companion", "tok_abc"),
    )
  }

  @Test
  fun serialization_decodesBackendPairAndSignalingEnvelopes() {
    val pairRaw = """
      {
        "status": "SUCCESS",
        "token": "signed.jwt",
        "expires_in": 2592000,
        "fcm_configured": false,
        "ice_servers": [{"urls": ["stun:stun.l.google.com:19302"]}]
      }
    """.trimIndent()
    val pair = NovaJson.decodeFromString(PairDeviceResponse.serializer(), pairRaw)
    assertEquals("SUCCESS", pair.status)
    assertEquals("signed.jwt", pair.token)
    assertEquals("stun:stun.l.google.com:19302", pair.iceServers.first().urls.first())

    val incomingRaw = """
      {
        "type": "ada_incoming_call",
        "call_id": "call_999",
        "priority": "critical",
        "reason": "Security secret check failed",
        "ws_path": "/ws/call/call_999"
      }
    """.trimIndent()
    val env = NovaJson.decodeFromString(SignalingEnvelope.serializer(), incomingRaw)
    assertEquals("ada_incoming_call", env.type)
    assertEquals("call_999", env.callId)
    assertEquals("critical", env.priority)
    assertTrue(env.reason.contains("Security"))
  }
}
