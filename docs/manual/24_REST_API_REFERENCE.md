# Chapter 24: REST & WebSocket API Reference

## API Base URL
- **HTTP REST**: `http://127.0.0.1:8000` (listens on `0.0.0.0:8000`)
- **WebSockets**: `ws://localhost:8000`

---

## 1. Health, Readiness & System Telemetry

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Returns kernel status (`"ok"`), mode, worker status, and initialized AI providers. |
| `GET` | `/ready` | Lightweight readiness probe for startup orchestration. |
| `GET` | `/version` | Returns service version metadata. |
| `GET` | `/metrics` | Runtime kernel and provider counters. |
| `GET` | `/api/telemetry` | Live host CPU per-core load (`psutil`), RAM usage, ADB phone battery/device status, and active model. |

---

## 2. Cognitive Chat, Briefings & Autonomous Missions

| Method | Endpoint | Request / Parameters | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/chat` / `/api/chat` | `{"message": "string", "session_id": "optional"}` | Executes prompt through Planner -> Capability Router -> Verification pipeline and pre-warms TTS response audio. |
| `GET` | `/api/briefing` | `force` (optional query bool) | Generates executive morning/status briefing with schedule, weather, and hardware context. |
| `GET` | `/api/missions` | — | Lists background and overnight autonomous missions. |
| `GET` | `/api/missions/{mission_id}` | `mission_id` path param | Retrieves status and report artifact for a specific mission. |
| `POST` | `/api/missions/run` | Mission payload | Launches an autonomous mission asynchronously. |
| `GET` | `/api/skills` | — | Lists registered executable skills. |
| `POST` | `/api/skills/{skill_name}/run` | Skill params | Runs a named ADA skill directly. |
| `POST` | `/api/skills/synthesize` | Skill synthesis payload | Synthesizes a reusable skill definition. |

---

## 3. Biometric Face Identity & Headless Live Vision

| Method | Endpoint | Payload / Behavior |
| :--- | :--- | :--- |
| `GET` | `/api/vision/faces` | Lists all enrolled people from the synced `known_faces/` + `face_gallery.json` registry. |
| `POST` | `/api/vision/faces/enroll` | `FaceEnrollPayload`: `{name, role, honorific, notes, image_paths, images_base64}` — enrolls one or more reference images. |
| `POST` | `/api/vision/faces/enroll-json` | JSON alias for `/api/vision/faces/enroll`. |
| `DELETE` | `/api/vision/faces/{name}` | Removes an enrolled person from the active gallery. |
| `POST` | `/api/vision/camera-frame` | `{"image_base64": "...", "live": false}` — pushes a browser/Electron WebRTC frame into backend warm cache. |
| `POST` | `/api/vision/faces/identify` | `{"image_base64": "optional", "live": true/false}` — detects & matches all faces in view; when `live=true` with matches, pre-warms Sonia HD greeting audio immediately. |
| `POST` | `/api/vision/live/stop` | Releases active backend OpenCV live camera capture handles cleanly. |

---

## 4. Voice Recognition & Pre-Warmed Sonia HD TTS

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` / `POST` | `/api/tts` | Synthesizes speech via `en-GB-SoniaNeural` (`text`, optional `voice`). Serves instant RAM-cached hits (`_TTS_CACHE`) or awaits in-flight pre-warm tasks before streaming audio bytes. |
| `POST` | `/api/voice/transcribe` | Transcribes uploaded audio (`audio/webm` or `audio/wav`) via Groq `whisper-large-v3-turbo` with acoustic guards. |
| `GET` | `/api/voice/wake/status` | Returns background `"Hey ADA"` listener state (`running`, `speaking`, energy threshold). |
| `POST` | `/api/voice/wake/toggle` | Starts or pauses the background `"Hey ADA"` wake-word daemon. |

---

## 5. Memory, Profile Graph & Phone Scanner

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/memory/tiered` | Returns tiered short-term, semantic (ChromaDB), and episodic (SQLite) memory summary. |
| `GET` | `/api/memory/profile` | Returns persistent `ProfileStore` graph (contacts, visual roles, groups) and habit context from `RoutineTracker`. |
| `POST` | `/api/memory/profile/contact` | Upserts contact aliases and platform handles (`whatsapp`, `instagram`, etc.). |
| `POST` | `/api/memory/profile/group` | Upserts group display names, emoji-safe `search_query`, aliases, and members. |
| `POST` | `/api/devices/scan-phone` | Scans connected Android phone over ADB for contacts, third-party apps, files, and visible WhatsApp chats (`phone_scanner.py`). |

---

## 6. Messaging Heads-Up, System Media & Volume

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/messaging/active` | Fetches active incoming message heads-up payload. |
| `POST` | `/api/messaging/incoming` / `/simulate` | Registers or simulates an incoming mobile message alert for the Dynamic Island. |
| `POST` | `/api/messaging/reply` / `/dismiss` | Dispatches reply or dismisses active notification card. |
| `GET` | `/api/system/media/current` | Reads active OS media playback session & metadata. |
| `POST` | `/api/system/media/control` | Triggers `play`, `pause`, `next`, or `prev` playback actions. |
| `POST` | `/api/system/media/seek` | Seeks media playback to target timestamp. |
| `GET` / `POST` | `/api/system/volume` | Reads or sets host Windows master audio volume. |

---

## 7. WebSocket Channels

- **`ws://localhost:8000/ws/chat`**: Bidirectional real-time chat channel streaming `message_user`, `message_chunk`, and `message_complete`.
- **`ws://localhost:8000/ws/events`**: Real-time telemetry & orchestration bus emitting `WAKE_WORD_DETECTED`, `WAKE_WORD_LISTENING`, `KERNEL_STARTED`, `PLANNING_STARTED`, `EXECUTION_STARTED`, `STREAM_CHUNK`, `PROVIDER_INVOKED`, `WORKSPACE_RENDER`, `CAPTURE_CAMERA_FRAME`, `INCOMING_MESSAGE`, `RESPONSE_COMPLETED`, and `ERROR`.
- **`ws://localhost:8000/ws/worker`**: Remote Windows execution worker channel for distributed cloud-mode control.
