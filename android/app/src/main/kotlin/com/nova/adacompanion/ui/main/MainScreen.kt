package com.nova.adacompanion.ui.main

import android.Manifest
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.navigation3.runtime.NavKey
import com.nova.adacompanion.service.ActiveCallState
import com.nova.adacompanion.service.CompanionUiState

@Composable
fun MainScreen(
  onItemClick: (NavKey) -> Unit,
  modifier: Modifier = Modifier,
  viewModel: MainScreenViewModel = viewModel(),
) {
  val state by viewModel.uiState.collectAsStateWithLifecycle()

  val permLauncher = rememberLauncherForActivityResult(
    contract = ActivityResultContracts.RequestMultiplePermissions(),
  ) { }

  val requestedPerms = remember {
    buildList {
      add(Manifest.permission.RECORD_AUDIO)
      if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        add(Manifest.permission.POST_NOTIFICATIONS)
      }
    }.toTypedArray()
  }

  AdaCompanionContent(
    state = state,
    modifier = modifier,
    onRequestPermissions = { permLauncher.launch(requestedPerms) },
    onPair = viewModel::pairWithPin,
    onToggleConnection = {
      if (state.companionConnected) viewModel.disconnectListener() else viewModel.connectListener()
    },
    onRefreshHistory = viewModel::refreshHistory,
    onAnswerIncoming = viewModel::answerIncoming,
    onDeclineIncoming = viewModel::declineIncoming,
    onToggleSpeak = viewModel::toggleVoiceCapture,
    onSendTextTurn = viewModel::sendTextTurn,
    onToggleMute = viewModel::toggleMute,
    onToggleSpeaker = viewModel::toggleSpeaker,
    onInterruptAda = viewModel::interruptAda,
    onEndCall = viewModel::endActiveCall,
  )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AdaCompanionContent(
  state: CompanionUiState,
  modifier: Modifier = Modifier,
  onRequestPermissions: () -> Unit = {},
  onPair: (url: String, pin: String, deviceName: String) -> Unit = { _, _, _ -> },
  onToggleConnection: () -> Unit = {},
  onRefreshHistory: () -> Unit = {},
  onAnswerIncoming: (com.nova.adacompanion.data.IncomingCallSignal) -> Unit = {},
  onDeclineIncoming: (com.nova.adacompanion.data.IncomingCallSignal) -> Unit = {},
  onToggleSpeak: (Boolean) -> Unit = {},
  onSendTextTurn: (String) -> Unit = {},
  onToggleMute: () -> Unit = {},
  onToggleSpeaker: () -> Unit = {},
  onInterruptAda: () -> Unit = {},
  onEndCall: () -> Unit = {},
) {
  var backendUrlInput by remember(state.backendUrl) { mutableStateOf(state.backendUrl) }
  var pinInput by remember { mutableStateOf("") }
  var deviceNameInput by remember(state.deviceName) { mutableStateOf(state.deviceName) }

  Scaffold(
    modifier = modifier.fillMaxSize(),
    containerColor = Color(0xFF070A12),
    topBar = {
      TopAppBar(
        title = {
          Column {
            Text("ADA Companion", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 18.sp)
            Text(
              text = if (state.companionConnected) "Signaling Online" else if (state.isPaired) "Paired • Standby" else "Unpaired",
              color = if (state.companionConnected) Color(0xFF10B981) else Color(0xFF94A3B8),
              fontSize = 12.sp,
            )
          }
        },
        colors = TopAppBarDefaults.topAppBarColors(containerColor = Color(0xFF0D1322)),
      )
    },
  ) { innerPadding ->
    LazyColumn(
      modifier = Modifier
        .fillMaxSize()
        .padding(innerPadding)
        .padding(horizontal = 16.dp, vertical = 12.dp),
      verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
      // Status Banner
      item {
        Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF111827))) {
          Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(state.statusBanner, color = Color(0xFFE2E8F0), style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
              OutlinedButton(onClick = onRequestPermissions) {
                Text("Grant Mic & Alerts")
              }
              if (state.isPaired) {
                Button(
                  onClick = onToggleConnection,
                  colors = ButtonDefaults.buttonColors(
                    containerColor = if (state.companionConnected) Color(0xFFEF4444) else Color(0xFF06B6D4),
                  ),
                ) {
                  Text(if (state.companionConnected) "Disconnect" else "Connect Listener")
                }
              }
            }
          }
        }
      }

      // Incoming call banner if open in-app
      state.incomingCall?.let { incoming ->
        item {
          Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF1E1B2E))) {
            Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
              Text(
                "INCOMING ADA CALL (${incoming.priority.uppercase()})",
                color = Color(0xFFF59E0B),
                fontWeight = FontWeight.Bold,
              )
              Text(incoming.reason, color = Color.White, style = MaterialTheme.typography.titleMedium)
              Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(
                  onClick = { onAnswerIncoming(incoming) },
                  colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF10B981)),
                ) { Text("Answer") }
                Button(
                  onClick = { onDeclineIncoming(incoming) },
                  colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
                ) { Text("Decline") }
              }
            }
          }
        }
      }

      // Active call console
      state.activeCall?.let { active ->
        item {
          ActiveCallCard(
            call = active,
            onToggleSpeak = onToggleSpeak,
            onSendTextTurn = onSendTextTurn,
            onToggleMute = onToggleMute,
            onToggleSpeaker = onToggleSpeaker,
            onInterruptAda = onInterruptAda,
            onEndCall = onEndCall,
          )
        }
      }

      // Pairing / Server configuration card
      item {
        Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF111827))) {
          Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("Pair with Windows PC", color = Color(0xFF22D3EE), fontWeight = FontWeight.SemiBold)
            OutlinedTextField(
              value = backendUrlInput,
              onValueChange = { backendUrlInput = it },
              label = { Text("NOVA Backend URL (LAN IP or https://...trycloudflare.com)") },
              modifier = Modifier.fillMaxWidth(),
              singleLine = true,
            )
            OutlinedTextField(
              value = deviceNameInput,
              onValueChange = { deviceNameInput = it },
              label = { Text("Device Name") },
              modifier = Modifier.fillMaxWidth(),
              singleLine = true,
            )
            OutlinedTextField(
              value = pinInput,
              onValueChange = { pinInput = it },
              label = { Text("6-Digit ADA PIN / TOTP") },
              visualTransformation = PasswordVisualTransformation(),
              modifier = Modifier.fillMaxWidth(),
              singleLine = true,
            )
            Button(
              onClick = {
                onPair(backendUrlInput, pinInput, deviceNameInput)
                pinInput = ""
              },
              enabled = !state.isBusy,
              modifier = Modifier.fillMaxWidth(),
            ) {
              Text(if (state.isPaired) "Re-Pair / Rotate Token" else "Pair Device")
            }
            Text(
              "Device ID: ${state.deviceId} • FCM Token: ${if (state.fcmTokenPresent) "Registered" else "Pending Firebase setup"}",
              color = Color(0xFF94A3B8),
              fontSize = 11.sp,
            )
          }
        }
      }

      // Recent call history header
      item {
        Row(
          modifier = Modifier.fillMaxWidth(),
          horizontalArrangement = Arrangement.SpaceBetween,
          verticalAlignment = Alignment.CenterVertically,
        ) {
          Text("Call History", color = Color.White, fontWeight = FontWeight.Bold)
          if (state.isPaired) {
            OutlinedButton(onClick = onRefreshHistory) { Text("Refresh") }
          }
        }
      }

      if (state.callHistory.isEmpty()) {
        item {
          Text("No ADA calls recorded yet.", color = Color(0xFF64748B), modifier = Modifier.padding(vertical = 8.dp))
        }
      } else {
        items(state.callHistory, key = { it.callId }) { rec ->
          Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF0E1420))) {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
              Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(rec.priority.uppercase(), color = Color(0xFF22D3EE), fontSize = 11.sp, fontWeight = FontWeight.Bold)
                Text(rec.status.uppercase(), color = Color(0xFF94A3B8), fontSize = 11.sp)
              }
              Text(rec.reason, color = Color.White, fontWeight = FontWeight.Medium)
              if (rec.outcomeSummary.isNotBlank()) {
                Text(rec.outcomeSummary, color = Color(0xFF94A3B8), fontSize = 12.sp)
              }
            }
          }
        }
      }
    }
  }
}

@Composable
private fun ActiveCallCard(
  call: ActiveCallState,
  onToggleSpeak: (Boolean) -> Unit,
  onSendTextTurn: (String) -> Unit,
  onToggleMute: () -> Unit,
  onToggleSpeaker: () -> Unit,
  onInterruptAda: () -> Unit,
  onEndCall: () -> Unit,
) {
  var quickText by remember { mutableStateOf("") }

  Card(colors = CardDefaults.cardColors(containerColor = Color(0xFF0A1D24))) {
    Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
      Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text("LIVE CALL WITH ADA", color = Color(0xFF10B981), fontWeight = FontWeight.Bold)
        Text("WebRTC: ${call.webrtcState}", color = Color(0xFF94A3B8), fontSize = 11.sp)
      }
      Text(call.reason, color = Color.White, style = MaterialTheme.typography.titleMedium)

      // Controls row 1: Talk & Interrupt
      Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
        Button(
          onClick = { onToggleSpeak(call.isCapturingMic) },
          modifier = Modifier.weight(1f),
          colors = ButtonDefaults.buttonColors(
            containerColor = if (call.isCapturingMic) Color(0xFFF59E0B) else Color(0xFF06B6D4),
          ),
        ) {
          Text(if (call.isCapturingMic) "Send Speech" else "Speak to ADA")
        }
        OutlinedButton(onClick = onInterruptAda) {
          Text("Interrupt")
        }
      }

      // Controls row 2: Mute / Speaker / End Call
      Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
        OutlinedButton(onClick = onToggleMute, modifier = Modifier.weight(1f)) {
          Text(if (call.muted) "Unmute" else "Mute")
        }
        OutlinedButton(onClick = onToggleSpeaker, modifier = Modifier.weight(1f)) {
          Text(if (call.speakerOn) "Speaker On" else "Earpiece")
        }
        Button(
          onClick = onEndCall,
          colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
        ) {
          Text("End")
        }
      }

      // Text fallback turn
      Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlinedTextField(
          value = quickText,
          onValueChange = { quickText = it },
          label = { Text("Type quick reply during call") },
          modifier = Modifier.weight(1f),
          singleLine = true,
        )
        Button(
          onClick = {
            onSendTextTurn(quickText)
            quickText = ""
          },
        ) { Text("Send") }
      }

      // Transcript
      if (call.transcript.isNotEmpty()) {
        Box(
          modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF060C14), RoundedCornerShape(10.dp))
            .padding(10.dp),
        ) {
          Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            call.transcript.takeLast(6).forEach { t ->
              Surface(color = Color.Transparent) {
                Text(
                  text = "${if (t.role == "user") "You" else "ADA"}: ${t.text}",
                  color = if (t.role == "user") Color(0xFF38BDF8) else Color(0xFFE2E8F0),
                  fontSize = 12.sp,
                )
              }
            }
          }
        }
      }
      Spacer(modifier = Modifier.height(2.dp))
    }
  }
}
