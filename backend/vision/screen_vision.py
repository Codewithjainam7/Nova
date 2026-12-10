import asyncio
import io
import re
from typing import Any, Dict, Optional

from PIL import Image

from backend.core.logger import app_logger
from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, ProviderType, Role
from backend.vision.analysis import OCRManager


def parse_screen_query(query: str) -> Optional[Dict[str, str]]:
    """Detects desktop or phone screen understanding/debugging queries without catching lock/sleep commands."""
    raw = (query or "").strip()
    q = raw.lower()
    if not q:
        return None
    if any(ex in q for ex in ("lock ", "unlock", "sleep", "screenshot folder", "organize screenshots", "delete", "clean")):
        return None

    screen_phrases = (
        "on my screen",
        "on the screen",
        "on screen",
        "at my screen",
        "read my screen",
        "analyze my screen",
        "analyse my screen",
        "check my screen",
        "inspect my screen",
        "summarize my screen",
        "describe my screen",
        "on my phone screen",
        "on phone screen",
        "look at phone screen",
        "read phone screen",
        "my laptop screen",
        "what's open on my screen",
        "whats open on my screen",
        "debug this error",
        "read this error",
    )
    if not any(p in q for p in screen_phrases):
        if not (
            ("screen" in q or "display" in q)
            and re.search(r"\b(look|see|read|what|check|explain|debug|summarize|describe|fix|analyze|analyse)\b", q)
        ):
            return None

    source = "phone" if any(k in q for k in ("phone screen", "mobile screen", "on phone", "my phone", "my mobile")) else "desktop"
    return {"source": source, "question": raw}


def _resize_png_for_vlm(png_bytes: bytes, max_width: int = 1600) -> bytes:
    """Downscales ultra-high-DPI screenshots cleanly so multimodal inference stays fast on hotspot."""
    try:
        img = Image.open(io.BytesIO(png_bytes))
        if img.width <= max_width:
            return png_bytes
        new_h = max(1, int(round(img.height * (max_width / float(img.width)))))
        resized = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    except Exception:
        return png_bytes


def capture_screen_bytes(source: str = "desktop", device_manager=None) -> Optional[bytes]:
    """Captures PNG screenshot bytes from desktop monitor 1 or connected Android phone."""
    src = (source or "desktop").lower().strip()
    if src == "phone":
        if device_manager is None:
            from backend.devices.core import DeviceManager
            device_manager = DeviceManager()
        raw = device_manager.capture_phone_screenshot()
        return _resize_png_for_vlm(raw) if raw else None

    from backend.vision.capture import ScreenCaptureManager
    raw = ScreenCaptureManager().capture_full_screen(monitor_index=1)
    return _resize_png_for_vlm(raw) if raw else None


async def analyze_screen_question(
    question: str,
    source: str = "desktop",
    image_bytes: Optional[bytes] = None,
    provider_manager=None,
    device_manager=None,
) -> Dict[str, Any]:
    """Captures laptop/phone screen, extracts local OCR, and answers with Vision LLM or OCR fallback."""
    src = (source or "desktop").lower().strip()
    if image_bytes is None:
        image_bytes = await asyncio.to_thread(capture_screen_bytes, src, device_manager)

    if not image_bytes:
        msg = (
            "I couldn't capture your phone screen right now, Boss. Make sure your phone is connected via ADB."
            if src == "phone"
            else "I couldn't capture your desktop screen right now, Boss."
        )
        return {"status": "no_screen", "source": src, "answer": msg, "ocr_text": ""}

    # Extract local WinRT/Tesseract OCR cleanly in parallel/fallback
    ocr_text = ""
    try:
        ocr_res = await asyncio.wait_for(OCRManager().extract(image_bytes), timeout=5.0)
        ocr_text = (ocr_res.full_text or "").strip()
    except Exception as oe:
        app_logger.debug(f"[ScreenVision] OCR extract notice: {oe}")

    prompt = (
        f"You are ADA, Jainam's concise Jarvis-style AI assistant.\n"
        f"Look at this {src} screenshot carefully and answer the user's request directly, accurately, and concisely (2-4 sentences unless code/errors require exact steps).\n"
        f"User request: {question}\n"
        + (f"\nOCR snippet on screen:\n{ocr_text[:1500]}" if ocr_text else "")
    )

    if provider_manager is not None:
        # Try multimodal-capable providers directly (Gemini then OpenRouter VL)
        for ptype in (ProviderType.GEMINI, ProviderType.OPENROUTER):
            try:
                req = GenerationRequest(
                    messages=[Message(role=Role.USER, content=prompt, images=[image_bytes])],
                    provider_type=ptype,
                    cognitive_domain=CognitiveDomain.VISION,
                    temperature=0.3,
                    max_tokens=500,
                    timeout=20.0,
                    retry_count=0,
                )
                resp = await asyncio.wait_for(provider_manager.generate(req), timeout=22.0)
                if resp and resp.content and resp.content.strip():
                    return {
                        "status": "ok",
                        "source": src,
                        "provider": resp.provider_used.value,
                        "answer": resp.content.strip(),
                        "ocr_text": ocr_text[:2000],
                    }
            except Exception as ve:
                app_logger.warning(f"[ScreenVision] Multimodal provider {ptype.value} fallback: {ve}")

        # Text-only OCR fallback via Groq/active LLM if both vision models failed
        if ocr_text:
            try:
                text_req = GenerationRequest(
                    messages=[
                        Message(
                            role=Role.USER,
                            content=(
                                f"Based only on this extracted OCR text from Jainam's {src} screen, answer concisely:\n"
                                f"Request: {question}\n\nScreen text:\n{ocr_text[:2800]}"
                            ),
                        )
                    ],
                    cognitive_domain=CognitiveDomain.REFLEX,
                    temperature=0.3,
                    max_tokens=400,
                    timeout=12.0,
                )
                resp = await asyncio.wait_for(provider_manager.generate(text_req), timeout=14.0)
                if resp and resp.content:
                    return {
                        "status": "ok",
                        "source": src,
                        "provider": f"{resp.provider_used.value}+ocr",
                        "answer": resp.content.strip(),
                        "ocr_text": ocr_text[:2000],
                    }
            except Exception as te:
                app_logger.debug(f"[ScreenVision] OCR LLM summary fallback failed: {te}")

    if ocr_text:
        preview = " ".join(ocr_text.splitlines()[:8])[:400]
        return {
            "status": "ok",
            "source": src,
            "provider": "local_ocr",
            "answer": f"Here is the visible text I read on your {src} screen: {preview}",
            "ocr_text": ocr_text[:2000],
        }

    return {
        "status": "error",
        "source": src,
        "answer": f"I captured the {src} screen, Boss, but couldn't analyze it right now.",
        "ocr_text": "",
    }


async def analyze_active_window_error(
    provider_manager=None,
    image_bytes: Optional[bytes] = None,
) -> Dict[str, Any]:
    """
    One-hotkey Error Co-Pilot (Alt+E):
    Captures active window metadata + screenshot, runs WinRT OCR / Vision LLM,
    and returns concise root cause + copyable fix command (never auto-executes commands).
    """
    import json as _json
    import re as _re
    from backend.core.focus_shield import focus_shield

    proc, title, _ = await asyncio.to_thread(focus_shield.get_foreground_info)
    if image_bytes is None:
        image_bytes = await asyncio.to_thread(capture_screen_bytes, "desktop")

    if not image_bytes:
        return {
            "status": "no_screen",
            "window": title,
            "process": proc,
            "answer": "Could not capture the active screen right now.",
            "copyable_command": "",
            "ocr_text": "",
        }

    ocr_text = ""
    try:
        ocr_res = await asyncio.wait_for(OCRManager().extract(image_bytes), timeout=5.0)
        ocr_text = (ocr_res.full_text or "").strip()
    except Exception:
        pass

    error_lines = [
        ln.strip() for ln in ocr_text.splitlines()
        if any(k in ln.lower() for k in ("error", "exception", "traceback", "failed", "errno", "typeerror", "syntaxerror", "exit code", "fatal"))
    ]
    focus_snippet = "\n".join(error_lines[:8]) or ocr_text[:1500]

    prompt = (
        f"You are ADA's Error Co-Pilot.\n"
        f"Active App: {proc or 'unknown'} | Window Title: {title or 'unknown'}\n"
        f"Analyze the visible error on screen cleanly and return ONLY a JSON object with keys:\n"
        f'  "summary": concise 1-2 sentence explanation of what failed and why,\n'
        f'  "fix": concise recommended fix,\n'
        f'  "command": single safe copyable terminal command or code snippet if helpful (else empty string "").\n\n'
        f"Extracted OCR Error Lines:\n{focus_snippet}"
    )

    if provider_manager is not None:
        for ptype in (ProviderType.GEMINI, ProviderType.GROQ, ProviderType.OPENROUTER):
            try:
                use_imgs = [image_bytes] if ptype in (ProviderType.GEMINI, ProviderType.OPENROUTER) else []
                req = GenerationRequest(
                    messages=[Message(role=Role.USER, content=prompt, images=use_imgs)],
                    provider_type=ptype,
                    cognitive_domain=CognitiveDomain.REFLEX,
                    temperature=0.2,
                    max_tokens=450,
                    timeout=14.0,
                )
                resp = await asyncio.wait_for(provider_manager.generate(req), timeout=16.0)
                raw = (resp.content or "").strip() if resp else ""
                raw_clean = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=_re.MULTILINE).strip()
                if raw_clean:
                    try:
                        parsed = _json.loads(raw_clean)
                        summary = str(parsed.get("summary", "")).strip()
                        fix = str(parsed.get("fix", "")).strip()
                        cmd = str(parsed.get("command", "")).strip()
                        answer = f"{summary} Fix: {fix}".strip() if fix else summary
                        return {
                            "status": "ok",
                            "window": title,
                            "process": proc,
                            "answer": answer or raw_clean,
                            "fix": fix,
                            "copyable_command": cmd,
                            "ocr_text": ocr_text[:2000],
                        }
                    except Exception:
                        return {
                            "status": "ok",
                            "window": title,
                            "process": proc,
                            "answer": raw_clean[:600],
                            "copyable_command": "",
                            "ocr_text": ocr_text[:2000],
                        }
            except Exception as ce:
                app_logger.debug(f"[ErrorCoPilot] Provider {ptype.value} fallback: {ce}")

    fallback_msg = error_lines[0] if error_lines else (ocr_text[:260] or "No readable error text found on screen.")
    return {
        "status": "ok" if ocr_text else "no_text",
        "window": title,
        "process": proc,
        "answer": f"[{proc or 'Window'}] Visible text/error: {fallback_msg}",
        "copyable_command": "",
        "ocr_text": ocr_text[:2000],
    }
