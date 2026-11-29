# Chapter 33: Release Notes & System Changelog

## ADA Mark VII.5 (November 2026) — Biometric Live Vision, Instant Voice & Phone Bridge
- **Offline Biometric Face Identity (`YuNet + SFace`)**: Added local ONNX multi-face detection and recognition (`backend/vision/face_identity.py`) with automatic filename-based enrollment syncing from `known_faces/`, unified identity aliases, and mentor honorific preservation (*Sir* / *Ma'am*).
- **Headless Live Vision HUD**: Added toggleable real-time recognition (`frontend/src/components/Vision/LiveVisionHUD.tsx`) triggered directly from the HUD pill without rendering an obstructing desktop camera window, backed by WebRTC + OpenCV fallback and clean hardware release (`POST /api/vision/live/stop`).
- **Low-Light & Group Photo Recovery**: Added multi-face simultaneous detection, HDR exposure bracketing, bright phone-screen contrast normalization, and tilt/rotation recovery so group shots and dim rooms recognize accurately.
- **Pre-Warmed Studio Voice Pipeline**: Added server-side TTS pre-warming (`_TTS_CACHE` + `_ensure_tts_task` in `backend/main.py`) synchronized with Live Vision and `/api/chat` responses, eliminating the multi-second delay between text display and spoken Sonia HD audio.
- **Android ADB Phone Scanner & WhatsApp Group Resolution**: Added `backend/devices/phone_scanner.py` and `ProfileStore` group/alias resolution (`search_query` for emoji-heavy group titles like WhatsApp study groups) plus headless File Explorer deletion & cleanup actions.
- **Codebase Hygiene & Verification**: Fixed a Python f-string `SyntaxError` in `ada_phone_guardian.py`, resolved 17 frontend `oxlint` warnings, normalized Python/TypeScript formatting cleanly, verified `tsc`/`vite` production build, and validated core behavior via `backend/tests/test_ada_training_and_vision.py` (`12/12` tests).

## ADA Mark IV (September 2026)
- **Rebranding**: Complete transition from NOVA to ADA across backend prompts, wake words, and 3D UI.
- **Speech Engine Overhaul**: Integrated Groq `whisper-large-v3-turbo` delivering ~150ms transcription speed.
- **Desktop Automation Priority**: Removed OAuth API bottlenecks; added native Windows URI & UIA controllers for Spotify and Settings.
- **3D Neural Canvas**: Upgraded Three.js geometry with dynamic voice amplitude pulse and MediaPipe gesture controls.
- **Security Hardening**: Resolved all Codexa security findings (safe Win32 APIs, sanitized loggers).

## NOVA v1.0 (Initial Release)
- Initial autonomous kernel, basic chatbot layout, ChromaDB memory prototype.
