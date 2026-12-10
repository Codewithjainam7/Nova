package com.nova.adacompanion.audio

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.util.Base64
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

class CallAudioEngine(context: Context) {
  private val appContext = context.applicationContext
  private val audioManager = appContext.getSystemService(Context.AUDIO_SERVICE) as AudioManager
  private val scope = CoroutineScope(Dispatchers.IO)

  private var audioRecord: AudioRecord? = null
  private var recordJob: Job? = null
  private var mediaPlayer: MediaPlayer? = null
  private var previousAudioMode: Int = AudioManager.MODE_NORMAL

  private val recordingFlag = AtomicBoolean(false)
  private val mutedFlag = AtomicBoolean(false)
  private val speakerFlag = AtomicBoolean(true)

  fun enterCallAudioMode(speakerOn: Boolean = true) {
    previousAudioMode = audioManager.mode
    audioManager.mode = AudioManager.MODE_IN_COMMUNICATION
    setSpeakerphone(speakerOn)
  }

  @Suppress("DEPRECATION")
  fun setSpeakerphone(enabled: Boolean) {
    speakerFlag.set(enabled)
    audioManager.isSpeakerphoneOn = enabled
  }

  fun setMuted(muted: Boolean) {
    mutedFlag.set(muted)
  }

  fun isMuted(): Boolean = mutedFlag.get()

  fun isSpeakerOn(): Boolean = speakerFlag.get()

  @SuppressLint("MissingPermission")
  fun startCapture(onPcmChunk: (ByteArray) -> Unit): Boolean {
    if (recordingFlag.get()) return true
    val sampleRate = 16000
    val minBuf = AudioRecord.getMinBufferSize(
      sampleRate,
      AudioFormat.CHANNEL_IN_MONO,
      AudioFormat.ENCODING_PCM_16BIT,
    )
    if (minBuf <= 0) return false
    val bufSize = (minBuf * 2).coerceAtLeast(3200)
    val recorder = runCatching {
      AudioRecord(
        MediaRecorder.AudioSource.VOICE_COMMUNICATION,
        sampleRate,
        AudioFormat.CHANNEL_IN_MONO,
        AudioFormat.ENCODING_PCM_16BIT,
        bufSize,
      )
    }.getOrNull() ?: return false

    if (recorder.state != AudioRecord.STATE_INITIALIZED) {
      recorder.release()
      return false
    }

    audioRecord = recorder
    recordingFlag.set(true)
    recorder.startRecording()
    recordJob = scope.launch {
      val buf = ByteArray(3200) // ~100ms at 16kHz PCM16
      while (isActive && recordingFlag.get()) {
        val read = recorder.read(buf, 0, buf.size)
        if (read > 0 && !mutedFlag.get()) {
          onPcmChunk(buf.copyOf(read))
        }
      }
    }
    return true
  }

  fun stopCapture() {
    recordingFlag.set(false)
    recordJob?.cancel()
    recordJob = null
    runCatching {
      audioRecord?.stop()
      audioRecord?.release()
    }
    audioRecord = null
  }

  fun playEncodedAudioBase64(audioBase64: String) {
    if (audioBase64.isBlank()) return
    val bytes = runCatching { Base64.decode(audioBase64, Base64.DEFAULT) }.getOrNull() ?: return
    if (bytes.isEmpty()) return
    scope.launch {
      stopPlayback()
      val ext = if (bytes.size >= 4 && bytes[0] == 'R'.code.toByte() && bytes[1] == 'I'.code.toByte()) ".wav" else ".mp3"
      val tmpFile = runCatching {
        File.createTempFile("ada_tts_", ext, appContext.cacheDir).apply { writeBytes(bytes) }
      }.getOrNull() ?: return@launch

      val mp = MediaPlayer().apply {
        setAudioAttributes(
          AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        )
        setDataSource(tmpFile.absolutePath)
        setOnCompletionListener { player ->
          runCatching { player.release() }
          runCatching { tmpFile.delete() }
          if (mediaPlayer === player) mediaPlayer = null
        }
        setOnErrorListener { player, _, _ ->
          runCatching { player.release() }
          runCatching { tmpFile.delete() }
          if (mediaPlayer === player) mediaPlayer = null
          true
        }
        prepare()
        start()
      }
      mediaPlayer = mp
    }
  }

  fun stopPlayback() {
    runCatching {
      mediaPlayer?.let { mp ->
        if (mp.isPlaying) mp.stop()
        mp.release()
      }
    }
    mediaPlayer = null
  }

  fun release() {
    stopCapture()
    stopPlayback()
    runCatching {
      audioManager.mode = previousAudioMode
      setSpeakerphone(false)
    }
  }
}
