package com.nova.adacompanion.ui.main

import androidx.activity.ComponentActivity
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import com.nova.adacompanion.service.CompanionUiState
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/** UI tests for [com.nova.adacompanion.ui.main.AdaCompanionContent]. */
class MainScreenTest {

  @get:Rule val composeTestRule = createAndroidComposeRule<ComponentActivity>()

  @Before
  fun setup() {
    composeTestRule.setContent {
      AdaCompanionContent(
        state = CompanionUiState(
          deviceId = "test_phone",
          statusBanner = "Ready to pair with ADA",
        )
      )
    }
  }

  @Test
  fun companionDashboard_rendersTitleAndStatus() {
    composeTestRule.onNodeWithText("ADA Companion").assertExists()
    composeTestRule.onNodeWithText("Ready to pair with ADA").assertExists()
  }
}
