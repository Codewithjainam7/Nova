package com.nova.adacompanion.webrtc

import android.content.Context
import com.nova.adacompanion.data.IceServerDto
import org.webrtc.AudioSource
import org.webrtc.AudioTrack
import org.webrtc.DataChannel
import org.webrtc.IceCandidate
import org.webrtc.MediaConstraints
import org.webrtc.MediaStream
import org.webrtc.PeerConnection
import org.webrtc.PeerConnectionFactory
import org.webrtc.RtpReceiver
import org.webrtc.SdpObserver
import org.webrtc.SessionDescription
import org.webrtc.audio.JavaAudioDeviceModule

class WebRtcAudioBridge(
  private val context: Context,
  private val onLocalOffer: (sdp: String, type: String) -> Unit,
  private val onIceCandidate: (IceCandidate) -> Unit,
  private val onStateChange: (PeerConnection.PeerConnectionState) -> Unit,
) {
  private var factory: PeerConnectionFactory? = null
  private var peerConnection: PeerConnection? = null
  private var audioSource: AudioSource? = null
  private var localAudioTrack: AudioTrack? = null

  fun startOffer(iceServers: List<IceServerDto>) {
    ensureFactory()
    val iceList = iceServers.flatMap { server ->
      server.urls.map { url ->
        PeerConnection.IceServer.builder(url).apply {
          if (!server.username.isNullOrBlank()) setUsername(server.username)
          if (!server.credential.isNullOrBlank()) setPassword(server.credential)
        }.createIceServer()
      }
    }.ifEmpty {
      listOf(PeerConnection.IceServer.builder("stun:stun.l.google.com:19302").createIceServer())
    }

    val rtcConfig = PeerConnection.RTCConfiguration(iceList).apply {
      sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN
    }

    val pc = factory?.createPeerConnection(
      rtcConfig,
      object : PeerConnection.Observer {
        override fun onSignalingChange(newState: PeerConnection.SignalingState?) {}
        override fun onIceConnectionChange(newState: PeerConnection.IceConnectionState?) {}
        override fun onIceConnectionReceivingChange(receiving: Boolean) {}
        override fun onIceGatheringChange(newState: PeerConnection.IceGatheringState?) {}
        override fun onIceCandidate(candidate: IceCandidate?) {
          if (candidate != null) onIceCandidate(candidate)
        }
        override fun onIceCandidatesRemoved(candidates: Array<out IceCandidate>?) {}
        override fun onAddStream(stream: MediaStream?) {}
        override fun onRemoveStream(stream: MediaStream?) {}
        override fun onDataChannel(dataChannel: DataChannel?) {}
        override fun onRenegotiationNeeded() {}
        override fun onAddTrack(receiver: RtpReceiver?, mediaStreams: Array<out MediaStream>?) {}
        override fun onConnectionChange(newState: PeerConnection.PeerConnectionState?) {
          if (newState != null) onStateChange(newState)
        }
      },
    ) ?: return

    peerConnection = pc
    val source = factory?.createAudioSource(MediaConstraints())
    audioSource = source
    val track = source?.let { factory?.createAudioTrack("ADA_CALL_AUDIO", it) }
    localAudioTrack = track
    if (track != null) {
      pc.addTrack(track, listOf("ADA_MEDIA_STREAM"))
    }

    val sdpConstraints = MediaConstraints().apply {
      mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveAudio", "true"))
      mandatory.add(MediaConstraints.KeyValuePair("OfferToReceiveVideo", "false"))
    }
    pc.createOffer(
      object : SdpObserver {
        override fun onCreateSuccess(desc: SessionDescription?) {
          if (desc == null) return
          pc.setLocalDescription(
            object : SdpObserver {
              override fun onCreateSuccess(p0: SessionDescription?) {}
              override fun onSetSuccess() {
                onLocalOffer(desc.description, desc.type.canonicalForm())
              }
              override fun onCreateFailure(err: String?) {}
              override fun onSetFailure(err: String?) {}
            },
            desc,
          )
        }
        override fun onSetSuccess() {}
        override fun onCreateFailure(err: String?) {}
        override fun onSetFailure(err: String?) {}
      },
      sdpConstraints,
    )
  }

  fun applyRemoteAnswer(sdp: String, sdpType: String = "answer") {
    val pc = peerConnection ?: return
    val type = if (sdpType.lowercase() == "offer") SessionDescription.Type.OFFER else SessionDescription.Type.ANSWER
    pc.setRemoteDescription(
      object : SdpObserver {
        override fun onCreateSuccess(p0: SessionDescription?) {}
        override fun onSetSuccess() {}
        override fun onCreateFailure(err: String?) {}
        override fun onSetFailure(err: String?) {}
      },
      SessionDescription(type, sdp),
    )
  }

  fun setMuted(muted: Boolean) {
    localAudioTrack?.setEnabled(!muted)
  }

  private fun ensureFactory() {
    if (factory != null) return
    val initOptions = PeerConnectionFactory.InitializationOptions.builder(context.applicationContext)
      .setEnableInternalTracer(false)
      .createInitializationOptions()
    PeerConnectionFactory.initialize(initOptions)
    val audioDeviceModule = JavaAudioDeviceModule.builder(context.applicationContext).createAudioDeviceModule()
    factory = PeerConnectionFactory.builder()
      .setAudioDeviceModule(audioDeviceModule)
      .createPeerConnectionFactory()
    audioDeviceModule.release()
  }

  fun close() {
    runCatching { peerConnection?.close() }
    peerConnection = null
    runCatching { localAudioTrack?.dispose() }
    localAudioTrack = null
    runCatching { audioSource?.dispose() }
    audioSource = null
  }
}
