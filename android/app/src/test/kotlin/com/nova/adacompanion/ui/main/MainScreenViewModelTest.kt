package com.nova.adacompanion.ui.main

import com.nova.adacompanion.data.CallRecordDto
import com.nova.adacompanion.service.CompanionUiState
import junit.framework.TestCase.assertEquals
import junit.framework.TestCase.assertFalse
import junit.framework.TestCase.assertTrue
import org.junit.Test

class MainScreenViewModelTest {
  @Test
  fun companionUiState_tracksPairingAndCallHistory() {
    val state = CompanionUiState(
      backendUrl = "http://192.168.0.10:8000",
      deviceId = "android_demo",
      isPaired = true,
      callHistory = listOf(CallRecordDto(callId = "call_1", reason = "Approval needed", status = "completed")),
    )
    assertTrue(state.isPaired)
    assertFalse(state.companionConnected)
    assertEquals(1, state.callHistory.size)
    assertEquals("completed", state.callHistory.first().status)
  }
}
