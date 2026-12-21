# Known Issues & Feature Flags

## FLAGGED — Fix Later
- **Skydive GUI Automation (`DIMITRESCU`)** — *Status: FLAGGED (2026-12-21, fix later per user)*
  - Reported by user as not working reliably after testing `NOVA-9DCAF8` (`download telegram desktop from brave broswer`) and subsequent retry.
  - Existing code in `backend/skydive/` and the Dashboard `Skydive` button are preserved for later debugging (marked `FLAGGED` in the UI drawer).
  - Follow-ups to investigate when unflagging: verify live routing from chat/HUD input into `DIMITRESCU`, confirm Brave launch/focus under Electron foreground lock, and evaluate a real visual planner loop for arbitrary GUI steps.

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
