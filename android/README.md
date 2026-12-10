# ADA Companion (Android Kotlin)

Native Android companion app for NOVA free internet-based ADA priority calling, push alerts, and WebRTC/WebSocket two-way audio.

## Capabilities

- **Secure Pairing**: Pairs against NOVA backend (`POST /api/communication/devices/pair`) using your 6-digit PIN or TOTP code; stores the signed session token inside Android `EncryptedSharedPreferences`. No secrets or PINs are stored in source control.
- **Incoming Priority Calls**: Receives high-priority incoming call signals via authenticated persistent WebSocket (`/ws/companion`) or Firebase Cloud Messaging (`AdaFirebaseMessagingService`), displaying a full-screen incoming call alert (`IncomingCallActivity`) and heads-up notification with Answer / Decline controls.
- **Two-Way Voice Session**: Supports WebRTC (`io.getstream:stream-webrtc-android`) SDP offer/answer audio setup and duplex WebSocket voice turns (`/ws/call/{call_id}`) integrated with NOVA STT (`SpeechRecognizer`) and ADA neural TTS (`SpeechSynthesizer`), including Mute, Barge-In Interrupt, Speaker toggle, and End Call.

## Setup Notes & Real-World Limitations

1. **Local PC Prerequisite**: This is an internet app call (no paid GSM/cellular telephony). Your Windows PC running NOVA backend must remain powered on and connected.
2. **Firebase Cloud Messaging (Optional for Killed-App Wake)**:
   - For waking the app when killed or behind Android Doze over mobile data, create a free Firebase project, download your `google-services.json`, place it at `android/app/google-services.json` (gitignored), and set `ADA_FIREBASE_CREDENTIALS=<path-to-service-account.json>` on the Windows backend.
   - Without Firebase credentials, active calls ring immediately while connected over LAN/Cloudflare Tunnel via `/ws/companion`.
3. **Android OEM Restrictions (POCO / Xiaomi / HyperOS / Android 14+)**:
   - Grant **Microphone** (`RECORD_AUDIO`), **Notifications** (`POST_NOTIFICATIONS`), **Display over lock screen / Full-screen intent**, and disable **MIUI Battery Saver** / enable **Autostart** on physical hardware before relying on locked-screen ringing.

## Local Build & Verification

```powershell
$env:JAVA_HOME="C:\Program Files\Android\Android Studio\jbr"
$env:ANDROID_HOME="$env:LOCALAPPDATA\Android\Sdk"
cd android
.\gradlew.bat testDebugUnitTest assembleDebug --no-daemon
```
