# Chapter 16: Vision, Biometric Face Identity & OCR Subsystem

## 1. Overview
ADA's Vision Subsystem (`backend/vision/` + `frontend/src/components/Vision/`) equips ADA with both desktop visual intelligence and local, privacy-first **biometric person recognition**:
- **Screen Capture & Visual Grounding**: Captures desktop viewports for OCR and Gemini Multimodal UI understanding.
- **Offline Biometric Face Identity (`YuNet + SFace`)**: Runs completely locally via OpenCV ONNX models (`face_detection_yunet_2023mar.onnx` and `face_recognition_sface_2021dec.onnx`) with automatic gallery sync from `known_faces/`.
- **Headless Live Vision (`LiveVisionHUD`)**: Toggleable real-time recognition in the HUD without rendering obstructing camera windows on screen.
- **MediaPipe Hand Gestures**: Webcam hand tracking (`useHandGestures.ts`) to orbit and scale the 3D Neural Brain.

---

## 2. Offline Biometric Face Identity (`backend/vision/face_identity.py`)

### 2.1 Architecture & Model Pipeline
- **Detector**: OpenCV `FaceDetectorYN` (`face_detection_yunet_2023mar.onnx`).
- **Embedder**: OpenCV `FaceRecognizerSF` (`face_recognition_sface_2021dec.onnx`) using cosine similarity (`COSINE_THRESHOLD = 0.363`).
- **Reference Gallery Auto-Sync**: Named images dropped into root `known_faces/` (for example `Devisri.jpeg`, `Devisri (2).png`, `Poonam Ma'am.jpg`, `Mithilesh Sir.jpeg`) are indexed into `backend/memory/faces/face_gallery.json` while filtering out non-person screenshots or stock filenames.
- **Alias & Honorific Preservation**: Recognizes filename variants (e.g., `Devisri`, `Devi`, `Devii`) as a unified identity and preserves mentor honorifics (`Sir`, `Ma'am`, `Professor`, `Dr.`) verbatim in verbal and HUD greetings.

### 2.2 Multi-Person Group Detection & Exposure Recovery
When inspecting live webcam frames or held-up phone photos (`identify_faces`):
1. **Multi-Face Group Greetings**: All recognized faces in a frame are extracted simultaneously, ranked without drowning secondary faces, and merged into natural combined greetings (e.g., *"Good evening, Boss — lovely to see Jyotsna Ma'am and Sherlyn Ma'am with you too!"*).
2. **Low-Light & Bright Screen ROI Recovery**: Evaluates exposure-bracketed frames and boosts/normalizes detected face regions so dark rooms and glossy smartphone screen photos still produce crisp embeddings.
3. **Orientation Recovery**: On single-shot voice/text commands (`allow_rotation=True`), evaluates upright orientation first and checks rotated fallbacks when held-up photos or mobile frames are tilted.

---

## 3. Headless Live Vision Pipeline (`LiveVisionHUD.tsx`)

Triggered from the **Live Vision** HUD pill (`useWidgetStore.isLiveVisionOpen`), Live Vision operates headlessly without opening a desktop camera preview popup:
1. **Dual Camera Acquisition**: Uses headless `<video>` + `<canvas>` frame sampling via Electron `navigator.mediaDevices.getUserMedia` (accepting dim low-light pixels while rejecting all-zero blank frames), with automatic fallback to backend OpenCV capture (`capture_webcam_frame`) when WebRTC stream acquisition times out.
2. **Real-Time Polling & Pre-Warmed Speech**: Sends periodic frames to `POST /api/vision/faces/identify` with `{ "live": true }`. When new or changed identities appear, the backend pre-warms Edge-TTS synthesis (`_ensure_tts_task`) immediately and returns recognized names and greetings.
3. **Clean Resource Release**: Toggling Live Vision off stops active MediaStream tracks on the frontend and invokes `POST /api/vision/live/stop` to release the backend OpenCV camera handle immediately.

---

## 4. Screen Capture, OCR & Hand Gestures
- **Real-Time Frame Grabbing (`backend/vision/capture.py`)**: Captures high-resolution desktop frames for UI verification and multimodal reasoning.
- **Visual Grounding (`backend/vision/analysis.py`)**: Uses Gemini Multimodal Vision and OCR to locate buttons, text boxes, and status badges on screen.
- **MediaPipe Hand Gestures (`frontend/src/hooks/useHandGestures.ts`)**: Extracts wrist position and thumb-index pinch distance to smoothly rotate and zoom the 3D Neural Brain while sharing passive frames via `window.__adaCaptureCameraFrame`.
