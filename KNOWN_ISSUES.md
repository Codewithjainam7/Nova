# Known Issues & Feature Flags

## Resolved (2026-12-21)
- **Skydive Live GUI Automation (`DIMITRESCU`)** — *Status: UPGRADED & LIVE*
  - Replaced shallow `max_depth=5` UIA reader (saw only `1` node on Brave/Electron) with deep interactive UIA walk (`max_depth=16`, `max_nodes=850`, verified live: **45 clickable controls on Brave in 317ms, zero screenshots**).
  - Added closed-loop AI UIA planner (`backend/skydive/live_agent.py`), live session endpoints (`/api/skydive/session/start`, `/api/skydive/session/stop`, `/api/skydive/execute`), and hands-free VAD continuous microphone loop (`frontend/src/hooks/useSkydiveLive.ts`) with English/Hindi/Hinglish STT auto-detect and Gemini fallback rotation.
  - Note: Skydive Live requires your microphone + an active AI provider (Groq/Gemini) for open-ended multi-step instructions; fast actions (`open`, `download ... from brave`, `scroll`, `press`, `observe screen`, `notepad`, `calculator`) run in <1s without LLM.

## Deferred
- **Modern Taskbar Dock v2 (`#9`)** — Disabled (`ENABLE_MODERN_DOCK = false`, `ENABLE_TASKBAR_TAB = false`) until user asks to resume it.
- **Local Ollama on `D:\` (`#7`)** — `ollama` binary is not installed yet on this PC (`D:\` has ~88.6 GB free). Install when ready for unlimited offline LLM fallback.
- **Git backup & push (`#8`)** — Uncommitted local changes preserved; commit/push only when explicitly requested.

## Completed Upgrades (2026-12-21)
- `#1` Telegram inline `Approve` / `Cancel` buttons (`callback_query` locked to `TELEGRAM_CHAT_ID`)
- `#2` Proactive Telegram mission alerts (`AWAITING_APPROVAL`, `COMPLETED`, `FAILED` / `BLOCKED`)
- `#3` Auto webcam white-flash photo on real Away Guard tamper alerts (`ADA_AWAY_CAPTURE_WEBCAM=1`)
- `#4` Album-art adaptive rim glow in Dynamic Island (canvas dominant color extractor + `Art Glow` toggle)
- `#5` Romanized / Hinglish Hindi lyrics toggle inside Dynamic Island Lyrics card
- `#6` One-tap Away Guard / 25m Focus timer pill in Dynamic Island
- `#10` Hindi & Hinglish offline commands + auto-detect STT language (voice + text + Telegram)
