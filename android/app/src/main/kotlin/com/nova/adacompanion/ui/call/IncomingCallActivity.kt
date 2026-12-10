package com.nova.adacompanion.ui.call

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.nova.adacompanion.MainActivity
import com.nova.adacompanion.data.IncomingCallSignal
import com.nova.adacompanion.service.AdaCompanionController
import com.nova.adacompanion.ui.theme.ADACompanionTheme

class IncomingCallActivity : ComponentActivity() {
  override fun onCreate(savedInstanceState: Bundle?) {
    super.onCreate(savedInstanceState)
    enableEdgeToEdge()

    val callId = intent.getStringExtra(EXTRA_CALL_ID).orEmpty()
    val signal = IncomingCallSignal(
      callId = callId,
      priority = intent.getStringExtra(EXTRA_PRIORITY) ?: "high",
      reason = intent.getStringExtra(EXTRA_REASON) ?: "ADA needs your decision",
      summary = intent.getStringExtra(EXTRA_SUMMARY) ?: "",
      wsPath = "/ws/call/$callId",
    )
    val controller = AdaCompanionController.get(applicationContext)

    setContent {
      ADACompanionTheme {
        IncomingCallScreen(
          signal = signal,
          onAnswer = {
            controller.answerCall(signal)
            startActivity(
              Intent(this, MainActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
              }
            )
            finish()
          },
          onDecline = {
            controller.declineCall(signal)
            finish()
          },
        )
      }
    }
  }

  companion object {
    const val EXTRA_CALL_ID = "extra_call_id"
    const val EXTRA_PRIORITY = "extra_priority"
    const val EXTRA_REASON = "extra_reason"
    const val EXTRA_SUMMARY = "extra_summary"
  }
}

@Composable
fun IncomingCallScreen(
  signal: IncomingCallSignal,
  onAnswer: () -> Unit,
  onDecline: () -> Unit,
) {
  val prioColor = when (signal.priority.lowercase()) {
    "critical" -> Color(0xFFEF4444)
    "high" -> Color(0xFFF59E0B)
    else -> Color(0xFF22D3EE)
  }

  Box(
    modifier = Modifier
      .fillMaxSize()
      .background(
        Brush.verticalGradient(
          colors = listOf(Color(0xFF060913), Color(0xFF0B1325), Color(0xFF060913)),
        )
      )
      .padding(24.dp),
  ) {
    Column(
      modifier = Modifier.fillMaxSize(),
      horizontalAlignment = Alignment.CenterHorizontally,
      verticalArrangement = Arrangement.SpaceBetween,
    ) {
      Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = Modifier.padding(top = 56.dp),
      ) {
        Surface(
          color = prioColor.copy(alpha = 0.2f),
          shape = RoundedCornerShape(999.dp),
        ) {
          Text(
            text = "ADA • ${signal.priority.uppercase()} CALL",
            color = prioColor,
            fontSize = 12.sp,
            fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp),
          )
        }
        Spacer(modifier = Modifier.height(24.dp))
        Text(
          text = "ADA Priority Call",
          color = Color.White,
          style = MaterialTheme.typography.headlineMedium,
          fontWeight = FontWeight.Bold,
        )
        Spacer(modifier = Modifier.height(12.dp))
        Text(
          text = signal.reason,
          color = Color(0xFFE2E8F0),
          style = MaterialTheme.typography.titleMedium,
          textAlign = TextAlign.Center,
        )
        if (signal.summary.isNotBlank()) {
          Spacer(modifier = Modifier.height(10.dp))
          Text(
            text = signal.summary,
            color = Color(0xFF94A3B8),
            style = MaterialTheme.typography.bodyMedium,
            textAlign = TextAlign.Center,
          )
        }
      }

      Row(
        modifier = Modifier
          .fillMaxWidth()
          .padding(bottom = 42.dp),
        horizontalArrangement = Arrangement.spacedBy(16.dp),
      ) {
        Button(
          onClick = onDecline,
          modifier = Modifier
            .weight(1f)
            .height(56.dp),
          shape = RoundedCornerShape(16.dp),
          colors = ButtonDefaults.buttonColors(containerColor = Color(0xFFDC2626)),
        ) {
          Text("Decline", color = Color.White, fontWeight = FontWeight.SemiBold)
        }
        Button(
          onClick = onAnswer,
          modifier = Modifier
            .weight(1f)
            .height(56.dp),
          shape = RoundedCornerShape(16.dp),
          colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF10B981)),
        ) {
          Text("Answer", color = Color(0xFF042217), fontWeight = FontWeight.Bold)
        }
      }
    }
  }
}
