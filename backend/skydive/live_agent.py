"""Real-time closed-loop Skydive Live AI agent driven directly by Windows UIA tree (no screenshots).

Loop per spoken or typed instruction:
1. Hard safety gate (blocks destructive shell commands & password fields).
2. <1ms deterministic fast-path via `skydive_runner.execute_gui_command`.
3. Closed-loop AI planner (`AIProviderManager`, `CognitiveDomain.REFLEX`, JSON mode):
   - Reads live UIA interactive controls (depth 16, Brave/Chrome/Electron/WinUI) + open windows.
   - Emits one safe structured action per turn.
   - Guards every proposed action via `evaluate_gui_command` + `KillSwitch`.
   - Executes real OS input (`WindowsInputDriver` / browser launch / window focus).
   - Re-reads live UIA state to verify change before deciding next step.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logger import app_logger
from backend.skydive.instant_and_safety import evaluate_gui_command
from backend.skydive.practical_runner import skydive_runner
from urllib.parse import urlparse

from backend.skydive.windows_control import (
    collect_uia_elements,
    find_control_by_name,
    focus_window_by_title,
    is_foreground_process,
    list_visible_windows,
    skydive_kill_switch,
    switch_browser_tab,
)

_SYSTEM_PROMPT = """You are DIMITRESCU, a real-time Windows desktop automation operator (Skydive Live).
You observe the live Windows UI Automation accessibility tree directly (no screenshots) and output EXACTLY ONE JSON object per turn.

Allowed actions (pick the single best next step):
- {"action": "focus_window", "title": "<substring of open window title>"}
- {"action": "open_app", "app": "<brave|chrome|edge|notepad|calculator|explorer|settings|vscode|...>"}
- {"action": "open_url", "url": "https://...", "browser": "brave|chrome|edge"}
- {"action": "download_app", "app": "<app name>", "browser": "brave|chrome|edge"}
- {"action": "click_ref", "ref_id": "#<number>", "label": "<element label>"}
- {"action": "type_text", "text": "<text to type into currently focused input>", "replace": true|false}
- {"action": "press_combo", "combo": "<enter|ctrl+l|ctrl+t|ctrl+w|ctrl+f|escape|tab|alt+left>"}
- {"action": "scroll", "direction": "down|up", "notches": 5}
- {"action": "wait", "seconds": 1.0}
- {"action": "ask_confirm", "reason": "<why human confirmation is needed before send/delete/pay/uninstall/install>"}
- {"action": "done", "summary": "<VERY SHORT natural 2-5 word spoken confirmation, e.g. 'Opened YouTube.', 'Switched to Brave.', 'Clicked Download.', 'Done.' — NO window titles, NO control counts, NO technical wording>"}
- {"action": "fail", "reason": "<honest 1-sentence reason why this cannot be done right now>"}

Rules:
1. NEVER claim done until you have actually performed the action and observed the expected change.
2. If the foreground window is ADA's own overlay and the user wants to control another open app (like Brave, Notepad, VS Code), call focus_window FIRST. NEVER call open_app for an app that already appears in Open Windows (note bracketed tags like [Brave], [Chrome], [Edge] — Brave drops '- Brave' from long tab titles!).
3. For downloading software from a browser (e.g. "download telegram desktop from brave"), use download_app right away.
4. For typing a URL or searching in a browser, focus Brave/Chrome, press ctrl+l, then type_text + press_combo enter, OR use open_url directly.
   When typing into a form field that already has placeholder/default text (like "Untitled form" or "Untitled Question"), set "replace": true so it selects all and replaces instead of appending.
5. NEVER click password fields or perform irreversible actions (send message, submit payment, delete files, uninstall, install) without ask_confirm.
6. On Google Forms, when asked to create a form or multi-question survey, NEVER click Gemini template suggestion ListItem cards ("Build a quiz...", "Collect RSVPs...", "Create a 5-question survey..."). Click "Help me create a form" (if modal isn't open), then click the ComboBox "Describe the form or quiz you want to create", set "replace": true when typing the user's prompt, then click "Create" -> "Create form" (or "Insert").
   When asked to add/change a banner or header image on Google Forms: click "Customize Theme" if the Theme sidebar isn't open -> click "Choose image" (or "Edit Header Image") -> click a suitable banner image option inside the header modal -> click "Insert".
7. After clicking a modal/reload button (like "Use here", "Leave", "Got it", "Close", "Create"), emit {"action": "wait", "seconds": 1.5} if the target input box is not yet visible — NEVER fall back to clicking "Address and search bar" when searching inside a webpage like WhatsApp or YouTube.
8. Output raw JSON ONLY. No markdown fences or extra text."""


def _parse_json_action(raw_text: str) -> Optional[Dict[str, Any]]:
    txt = (raw_text or "").strip()
    if not txt:
        return None
    # Strip markdown fences if a model ignores json_mode
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", txt, flags=re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except Exception:
            pass
    return None


def _format_window_label(w: Dict[str, Any]) -> str:
    title = str(w.get("title") or "").strip()
    app = str(w.get("app") or "").strip()
    if app and app.lower() not in title.lower():
        return f"{title} [{app}]"
    return title


def _uia_digest(uia: Dict[str, Any], open_windows: List[Dict[str, Any]]) -> str:
    win = uia.get("window_title") or "Unknown"
    els = uia.get("elements") or []
    lines = [
        f"Foreground Window: {win}",
        "Open Windows: " + (", ".join(_format_window_label(w) for w in open_windows[:10]) or "(none)"),
        f"Visible UIA Controls ({len(els)}):",
    ]
    for e in els[:55]:
        name = str(e.get("name") or "").replace("\n", " ")[:60]
        role = str(e.get("role") or "Element")
        cx, cy = (e.get("center") or [0, 0])[:2]
        lines.append(f"  {e.get('ref_id')} [{role}] \"{name}\" @({cx},{cy})")
    return "\n".join(lines)


def _state_signature(uia: Dict[str, Any]) -> Tuple[str, int, Tuple[str, ...]]:
    els = uia.get("elements") or []
    labels = tuple(str(e.get("name") or "")[:24] for e in els[:12])
    return (str(uia.get("window_title") or ""), len(els), labels)


_KNOWN_SITES: Dict[str, Tuple[str, str]] = {
    "youtube": ("YouTube", "https://www.youtube.com/"),
    "google": ("Google", "https://www.google.com/"),
    "github": ("GitHub", "https://github.com/"),
    "gmail": ("Gmail", "https://mail.google.com/"),
    "mail": ("Gmail", "https://mail.google.com/"),
    "instagram": ("Instagram", "https://www.instagram.com/"),
    "whatsapp": ("WhatsApp Web", "https://web.whatsapp.com/"),
    "reddit": ("Reddit", "https://www.reddit.com/"),
    "chatgpt": ("ChatGPT", "https://chatgpt.com/"),
    "spotify": ("Spotify Web", "https://open.spotify.com/"),
    "netflix": ("Netflix", "https://www.netflix.com/"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/"),
    "twitter": ("X", "https://x.com/"),
    "x": ("X", "https://x.com/"),
    "facebook": ("Facebook", "https://www.facebook.com/"),
    "amazon": ("Amazon", "https://www.amazon.in/"),
    "maps": ("Google Maps", "https://maps.google.com/"),
    "drive": ("Google Drive", "https://drive.google.com/"),
    "docs": ("Google Docs", "https://docs.new"),
    "google docs": ("Google Docs", "https://docs.new"),
    "forms": ("Google Forms", "https://forms.new"),
    "google forms": ("Google Forms", "https://forms.new"),
    "sheets": ("Google Sheets", "https://sheets.new"),
    "google sheets": ("Google Sheets", "https://sheets.new"),
    "slides": ("Google Slides", "https://slides.new"),
    "google slides": ("Google Slides", "https://slides.new"),
    "colab": ("Google Colab", "https://colab.research.google.com/"),
    "meet": ("Google Meet", "https://meet.google.com/"),
}


_CURRENT_TAB_RE = re.compile(
    r"\b(?:in\s+(?:this|the\s+current|current|same|active)\s+tab|on\s+(?:this|current|same)\s+tab|this\s+tab|here|isi\s+tab|is\s+tab|yahan|yahin)\b",
    re.IGNORECASE,
)


def _repair_stt_homophones(text: str) -> str:
    """Fix frequent Whisper / Gemini Indian-English & desktop command mishears before intent parsing."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return ""
    fixes = (
        # "in this type" / "this type" -> "in this tab" (classic Indian-English STT homophone!)
        (r"\b(in\s+this|this|the\s+current|current|same|new)\s+type\b", r"\1 tab"),
        (r"\bcontrol\s*(?:\+|plus)\s*([a-z0-9])\b", r"ctrl+\1"),
        (r"\bctrl\s*\+\s*([a-z0-9])\b", r"ctrl+\1"),
        (r"\bctrl\s+([a-z0-9])\b", r"ctrl+\1"),
        (r"\bgoogle\s+farms?\b", "google forms"),
        (r"\b(?:u\s*tube|you\s*tube)\b", "youtube"),
        (r"\bwhat(?:'s|s)?\s+app\b", "whatsapp"),
        (r"\bbds\b", "bbs"),
        (r"\bgt\s*6\b", "gta 6"),
        (r"\bgta\s*six\b", "gta 6"),
        (r"\bgta\s*vi\b", "gta 6"),
        (r"\bbrav(?:e)?\s+broswer\b", "brave browser"),
        (r"\bform\s+new\b", "forms.new"),
        (r"\bforms\s+new\b", "forms.new"),
        (r"\bdocs\s+new\b", "docs.new"),
    )
    for pat, rep in fixes:
        t = re.sub(pat, rep, t, flags=re.IGNORECASE)
    return t.strip()


def _known_hosts() -> set:
    hosts = set()
    for _, url in _KNOWN_SITES.values():
        h = (urlparse(url).hostname or "").lower().lstrip("www.")
        if h:
            hosts.add(h)
    return hosts


_KNOWN_HOSTS = _known_hosts()


def _is_url_grounded(url: str, goal: str) -> bool:
    """Freefall-style OpenTarget guard: reject LLM-invented domains like bravedare.com or bbs.com!"""
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme.lower() not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower().strip()
        if not host or "." not in host:
            return False
        host_bare = host[4:] if host.startswith("www.") else host
        if host_bare in _KNOWN_HOSTS:
            return True
        # Allow search URLs only on known search engines
        if host_bare in {"search.brave.com", "www.google.com", "google.com", "www.youtube.com", "youtube.com"}:
            return True
        # Otherwise the user MUST have literally spoken/typed that domain!
        g_low = (goal or "").lower()
        return host_bare in g_low or host in g_low
    except Exception:
        return False


_INTENT_NORMALIZER_PROMPT = """You normalize a noisy spoken Windows laptop voice command into EXACTLY ONE JSON intent.
The user speaks Indian English or Hinglish. The first word ("Open", "Switch", "Search") may be missing from STT clipping.

Output JSON ONLY (no markdown):
- Open a KNOWN website or a domain the user explicitly spoke: {"intent":"open_url","url":"https://...","label":"Google Forms","browser":"brave","in_current_tab":true|false}
  (Known: Google Forms=https://forms.new, Docs=https://docs.new, Sheets=https://sheets.new, Slides=https://slides.new, YouTube=https://www.youtube.com/, WhatsApp=https://web.whatsapp.com/, GitHub=https://github.com/, Gmail=https://mail.google.com/, Drive=https://drive.google.com/, ChatGPT=https://chatgpt.com/)
  CRITICAL: NEVER invent a .com/.org/.net URL from spoken words unless the user explicitly said that domain!
- Search web/YouTube: {"intent":"search","platform":"youtube|google|brave","query":"...","browser":"brave","in_current_tab":true|false}
- Switch window: {"intent":"switch_window","title":"Brave|Notepad|..."}
- Switch browser tab: {"intent":"switch_tab","query":"YouTube|WhatsApp|Google Forms|...","browser":"brave|chrome|edge"}
- Create a Google Form survey via Gemini: {"intent":"forms_create","prompt":"..."}
- GUI click/type/scroll/shortcut/download on screen: {"intent":"gui","command":"<cleaned English command>"}
- Unclear/single word/too ambiguous: {"intent":"clarify","question":"<short 1-sentence question>"}

Examples:
- "Google Forms in this type." -> {"intent":"open_url","url":"https://forms.new","label":"Google Forms","browser":"brave","in_current_tab":true}
- "forms in this tab" -> {"intent":"open_url","url":"https://forms.new","label":"Google Forms","browser":"brave","in_current_tab":true}
- "switch to brave window" -> {"intent":"switch_window","title":"Brave"}
- "now can you switch to youtube tab open in brave" -> {"intent":"switch_tab","query":"YouTube","browser":"brave"}
- "put youtube here" -> {"intent":"open_url","url":"https://www.youtube.com/","label":"YouTube","browser":"brave","in_current_tab":true}
- "bbs gta 6 youtube" -> {"intent":"search","platform":"youtube","query":"bbs gta 6","browser":"brave","in_current_tab":false}
- "make 7 question tech news survey using gemini" -> {"intent":"forms_create","prompt":"Create a 7-question multiple choice survey about the latest tech news"}
Note: If the user asks for a SPECIFIC tab inside a browser (e.g. YouTube tab, WhatsApp tab, Forms tab), emit "switch_tab" — NEVER "switch_window"! If they only name an app/browser window, emit "switch_window"."""


def _to_spoken(msg: str, fallback: str = "Done.") -> str:
    """Short natural spoken reply (never reads verbose technical paths/counts/quotes)."""
    m = (msg or "").strip()
    low = m.lower()
    if not m:
        return fallback
    if "focused window" in low or "brought window" in low:
        app_hit = re.search(r"'\s*\[([^\]]+)\]", m)
        if app_hit:
            return f"Switched to {app_hit.group(1).strip()}."
        hit = re.search(r"'([^']+)'", m)
        if hit:
            short = hit.group(1).split(" - ")[-1].strip()
            return f"Switched to {short}."
        return "Switched."
    if "opened https://" in low or "opened http://" in low:
        for kw, (lbl, _) in _KNOWN_SITES.items():
            if kw in low:
                return f"Opened {lbl}."
        if "telegram" in low:
            return "Opened Telegram download."
        return "Opened."
    if "opened and verified" in low:
        if "verified text written into notepad" in low:
            return "Wrote it in Notepad."
        name = re.sub(r"^opened and verified\s+", "", m, flags=re.I).rstrip(".")
        return f"Opened {name}."
    if low.startswith("scrolled "):
        return "Scrolled up." if "up" in low else "Scrolled down."
    if low.startswith("type_text:"):
        return "Typed it."
    if low.startswith("click_ref:"):
        hit = re.search(r"'([^']+)'", m)
        return f"Clicked {hit.group(1)[:28]}." if hit else "Clicked."
    if low.startswith("focus_window:"):
        hit = re.search(r"'([^']+)'", m)
        if hit:
            return f"Switched to {hit.group(1).split(' - ')[-1].strip()}."
        return "Switched."
    if low.startswith("clicked "):
        hit = re.search(r"'([^']+)'", m)
        return f"Clicked {hit.group(1)[:28]}." if hit else "Clicked."
    if low.startswith("seeing "):
        hit = re.search(r"'([^']+)'", m)
        short = hit.group(1).split(" - ")[-1].strip() if hit else "your screen"
        return f"Looking at {short}."
    # Trim anything technical/long to first short clause
    m = re.sub(r"\s*\([^)]*\)", "", m)
    m = re.sub(r"\b\d+\s+live\s+controls\.?", "", m, flags=re.I).strip()
    return (m.split(".")[0].strip() + ".") if len(m) > 60 else (m if m.endswith(".") else m + ".")


def _extract_tab_switch(text: str) -> Optional[Tuple[str, str]]:
    """Parse natural browser tab switch requests like 'Now can you switch to YouTube tab open in Brave.' -> ('youtube', 'brave')."""
    low = re.sub(r"\s+", " ", (text or "").lower().strip(" .!?"))
    if "tab" not in low or re.search(r"\b(?:new|next|prev|previous|close|reopen|restore|reload|refresh)\s+tab\b", low):
        return None
    if re.search(r"\b(?:in\s+(?:this|the\s+current|current|same|active)|on\s+(?:this|current|same)|this|isi)\s+tab\b", low):
        return None
    if re.search(r"\b(?:and|then)\b", low):
        return None

    browser = ""
    # Strip leading conversational fillers + optional "in Brave"
    cleaned = re.sub(
        r"^(?:(?:now|ok|okay|alright|so|and|then|hey|well|please)[,\s]+)*",
        "",
        low,
    ).strip()
    m_lead_br = re.match(r"^(?:in|on)\s+(brave|chrome|edge)(?:\s+browser)?[,\s]+(.+)$", cleaned)
    if m_lead_br:
        browser = m_lead_br.group(1)
        cleaned = m_lead_br.group(2).strip()

    cleaned = re.sub(
        r"^(?:can\s+you\s+|could\s+you\s+|would\s+you\s+|please\s+)+",
        "",
        cleaned,
    ).strip()
    m_act = re.match(
        r"^(?:switch\s+(?:to|over\s+to)|focus(?:\s+on)?|go\s+to|show(?:\s+me)?|bring\s+up|open(?:\s+the)?|jump\s+to|click(?:\s+on)?)\s+(?:the\s+|my\s+)?(.+)$",
        cleaned,
    )
    if not m_act:
        return None
    body = m_act.group(1).strip()

    # Extract trailing "... tab [which is / that is / currently] [open/opened] [in/on Brave]"
    m_trail = re.match(
        r"^(.+?)\s+tabs?(?:\s+(?:which\s+is|that\s+is|currently|already))?(?:\s+(?:open|opened))?(?:\s+(?:in|on|of)\s+(brave|chrome|edge)(?:\s+browser)?)?$",
        body,
    )
    if not m_trail:
        m_br_first = re.match(r"^(brave|chrome|edge)(?:'s|\s+browser)?\s+(.+?)\s+tabs?$", body)
        if not m_br_first:
            return None
        browser = browser or m_br_first.group(1)
        tab_query = m_br_first.group(2).strip()
    else:
        tab_query = m_trail.group(1).strip()
        if m_trail.group(2):
            browser = browser or m_trail.group(2)

    tab_query = re.sub(r"^(?:the|my|that|a|an)\s+", "", tab_query).strip()
    if not tab_query or tab_query in ("brave", "chrome", "edge", "browser", "this", "that", "it"):
        return None
    return (tab_query, browser)


def _resolve_site_from_text(text: str) -> Optional[Tuple[str, str, str]]:
    """Matches 'open youtube in brave', 'forms in this tab', 'google forms here' -> (label, url, browser)."""
    hit = _resolve_site_ex(text)
    return (hit[0], hit[1], hit[2]) if hit else None


def _resolve_site_ex(text: str) -> Optional[Tuple[str, str, str, bool]]:
    """Extended site resolver returning (label, url, browser, in_current_tab)."""
    low = re.sub(r"\s+", " ", (text or "").lower().strip(" .!?"))
    browser = "brave" if "brave" in low else ("chrome" if "chrome" in low else ("edge" if "edge" in low else ""))
    in_current_tab = bool(_CURRENT_TAB_RE.search(low)) and "new tab" not in low

    # Strip leading polite + "open new tab [in brave] and"
    cleaned = re.sub(
        r"^(?:can\s+you\s+|could\s+you\s+|please\s+)?(?:open\s+(?:a\s+)?new\s+tab(?:\s+(?:in|on)\s+(?:brave|chrome|edge))?\s*(?:and|then)\s*)?",
        "",
        low,
    ).strip()
    # Strip trailing "in this tab" / "in brave" / "here"
    cleaned = re.sub(
        r"\s+(?:in\s+(?:this|the\s+current|current|same|active|a\s+new|new)\s+tab|on\s+(?:this|current|same)\s+tab|this\s+tab|new\s+tab|here|isi\s+tab|yahan|yahin)(?:\s+(?:in|on)\s+(?:brave|chrome|edge)(?:\s+browser)?)?$",
        "",
        cleaned,
    ).strip()
    cleaned = re.sub(r"\s+(?:in|on|via)\s+(?:brave|chrome|edge)(?:\s+browser)?$", "", cleaned).strip()
    # Allow verb-less clipped STT like "google forms" or "forms" ONLY when "this tab" / "new tab" was specified
    m = re.match(r"^(?:open|go\s+to|launch|visit|put|load|show)\s+(?:the\s+)?(.+)$", cleaned)
    if m:
        target = m.group(1).strip().rstrip(".")
    elif in_current_tab or "new tab" in low:
        target = cleaned.rstrip(".")
    else:
        return None

    if target in _KNOWN_SITES:
        lbl, url = _KNOWN_SITES[target]
        return lbl, url, browser, in_current_tab
    if re.match(r"^[a-z0-9-]+\.(?:com|in|org|net|io|ai|co|dev|new)$", target):
        return target, f"https://{target}/", browser, in_current_tab
    return None


def _normalize_hinglish_skydive(text: str) -> str:
    """Normalizes common Hindi/Hinglish Skydive voice commands into canonical English."""
    t = re.sub(r"\s+", " ", (text or "").strip())
    low = t.lower()
    patterns = (
        (r"^(?:brave|chrome|edge|notepad|calculator|youtube|settings)\s+(?:kholo|khol\s+do|chalu\s+karo|open\s+karo)$", lambda m: f"open {m.group(0).split()[0]}"),
        (r"^(?:brave|chrome|edge|notepad|calculator|youtube|antigravity)\s+(?:pe|par|me|mein)\s+(?:switch\s+karo|jao|chalo|aao)$", lambda m: f"switch to {m.group(0).split()[0]}"),
        (r"^(?:neeche|niche|down)\s+scroll\s+kar(?:o|do)?$", lambda _: "scroll down 5"),
        (r"^(?:upar|up)\s+scroll\s+kar(?:o|do)?$", lambda _: "scroll up 5"),
        (r"^(?:naya|new)\s+tab\s+khol(?:o|do)?$", lambda _: "new tab"),
        (r"^youtube\s+(?:pe|par|me|mein)\s+(.+?)\s+(?:search|dhundo|dikhao|chalao|play)\s*(?:karo|kar\s+do)?$", lambda m: f"search {m.group(1)} in youtube"),
        (r"^(.+?)\s+youtube\s+(?:pe|par|me|mein)\s+(?:search|dhundo|dikhao|chalao|play)\s*(?:karo|kar\s+do)?$", lambda m: f"search {m.group(1)} in youtube"),
        (r"^google\s+(?:pe|par|me|mein)\s+(.+?)\s+(?:search|dhundo)\s*(?:karo|kar\s+do)?$", lambda m: f"search {m.group(1)} in google"),
        (r"^([a-z0-9 ._+]{2,24})\s+download\s+kar(?:o|do)?(?:\s+brave\s+(?:se|me|par))?$", lambda m: f"download {m.group(1)} from brave browser"),
    )
    for pat, repl in patterns:
        m = re.match(pat, low.strip(" .!?"))
        if m:
            return repl(m)
    return t


def _resolve_search_from_text(text: str, active_window: str = "") -> Optional[Tuple[str, str, str]]:
    """Matches 'search bbs gta 6 in youtube', 'play ... on youtube', or 'search ...' -> (label, url, browser)."""
    from urllib.parse import quote_plus

    raw = re.sub(r"\s+", " ", (text or "").strip(" .!?"))
    low = raw.lower()
    browser = "brave" if "brave" in low else ("chrome" if "chrome" in low else ("edge" if "edge" in low else ""))

    m = re.match(
        r"^(?:can\s+you\s+|could\s+you\s+|please\s+)?(?:search|find|look\s+up|play|show)\s+(?:for\s+)?(.+?)$",
        raw,
        flags=re.IGNORECASE,
    )
    if not m:
        return None
    body = m.group(1).strip()
    body_low = body.lower()

    is_yt = bool(re.search(r"\b(?:on|in|from)\s+youtube\b|\byoutube\b", body_low)) or (
        "youtube" in (active_window or "").lower()
        and not re.search(r"\b(?:google|brave\s+search|files?|downloads?|settings?)\b", body_low)
    )
    # Strip trailing platform/browser phrases from the search query itself
    query = re.sub(
        r"\s+(?:on|in|from|via|using)\s+(?:youtube|google|brave(?:\s+browser)?|chrome(?:\s+browser)?|edge(?:\s+browser)?|the\s+web)\b.*$",
        "",
        body,
        flags=re.IGNORECASE,
    ).strip()
    query = re.sub(r"^(?:youtube|google)\s+(?:for\s+)?", "", query, flags=re.IGNORECASE).strip()
    if len(query) < 2:
        return None

    if is_yt:
        return ("YouTube", f"https://www.youtube.com/results?search_query={quote_plus(query)}", browser or "brave")
    if re.search(r"\b(?:on|in)\s+google\b", body_low):
        return ("Google", f"https://www.google.com/search?q={quote_plus(query)}", browser or "brave")
    if low.startswith(("search ", "can you search ", "could you search ", "please search ", "look up ")):
        return ("Brave", f"https://search.brave.com/search?q={quote_plus(query)}", browser or "brave")
    return None


def _normalize_confirm_text(text: str) -> str:
    """Strip internal punctuation so 'Yes. Do it.' and 'Yes, do control + W.' match cleanly."""
    t = _repair_stt_homophones(text or "").lower()
    t = re.sub(r"[^\w\s+]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_APPROVE_RE = re.compile(
    r"^(?:(?:yes|yeah|yep|yup|ok|okay|sure|fine|haan|ha|you)\s+)?"
    r"(?:please\s+|do\s+)?(?:it|that|this|proceed|approve(?:d)?|confirm(?:ed)?|go\s+ahead|"
    r"publish(?:\s+it|\s+the\s+form)?|send(?:\s+it|\s+directly|\s+it\s+directly)?|"
    r"close(?:\s+it|\s+tab|\s+this\s+tab|\s+the\s+tab)?|"
    r"ctrl\+w|ctrl\s+w|control\s+w|ctrl\+q|alt\+f4|kar\s+do|karo|bhej\s+do|band\s+karo|kar\s+de|publicity)$"
    r"|^(?:yes|yeah|yep|yup|ok|okay|sure|fine|haan|ha)(?:\s+please)?$",
    re.IGNORECASE,
)
_CANCEL_RE = re.compile(
    r"^(?:no|nope|cancel|abort|don\s*t(?:\s+do\s+it|\s+send)?|stop|never\s*mind|nahi|mat\s+karo|mat\s+bhejo|ruko|"
    r"leave\s+it|i(?:\s+will|\s*ll)\s+send(?:\s+it)?|let\s+me\s+send(?:\s+it)?|give\s+me\s+control|my\s+control|keep\s+(?:it\s+)?draft(?:ed)?)$",
    re.IGNORECASE,
)


def _format_confirm_spoken(risk_words: List[str]) -> str:
    """Ask a natural choice question for send/submit actions so user chooses direct send vs manual control."""
    rw_low = [str(w).lower() for w in (risk_words or [])]
    if any(w.startswith(("send", "repl", "forward")) for w in rw_low):
        return "Should I send it directly, or leave it for you to send?"
    if any(w.startswith("submit") for w in rw_low):
        return "Should I submit it directly, or leave it for you to review?"
    short_act = rw_low[0] if rw_low else "continue"
    return f"Say yes to {short_act}."


def _is_stop_phrase(text: str) -> bool:
    q = re.sub(r"\s+", " ", (text or "").lower().strip().rstrip(".!?"))
    return q in {
        "stop skydive",
        "skydive stop",
        "turn off skydive",
        "exit skydive",
        "close skydive",
        "stop listening",
        "skydive band karo",
        "ruk jao",
    }


class SkydiveLiveSession:
    """Maintains live Skydive ON/OFF session state, step timeline, and closed-loop AI execution."""

    def __init__(self, provider_manager: Any = None):
        self._provider_manager = provider_manager
        self._lock = asyncio.Lock()
        self.active: bool = False
        self.mode: str = "idle"  # idle | listening | observing | acting | thinking | awaiting_approval | stopped | error
        self.current_goal: str = ""
        self.target_window: str = ""
        self.last_target_window: str = ""
        self.last_uia_count: int = 0
        self.last_action: str = ""
        self.steps: List[Dict[str, Any]] = []
        self.pending_confirm: Optional[Dict[str, Any]] = None
        self.started_at: float = 0.0

    def _get_pm(self):
        if self._provider_manager is not None:
            return self._provider_manager
        try:
            from backend.core.di import di_container
            from backend.providers.core import AIProviderManager

            pm = di_container.resolve(AIProviderManager)
            if pm is not None:
                return pm
        except Exception:
            pass
        try:
            from backend.providers.core import AIProviderManager

            pm = AIProviderManager()
            pm.bootstrap()
            self._provider_manager = pm
            return pm
        except Exception:
            return None

    def _push_step(self, kind: str, detail: str) -> None:
        self.last_action = detail
        self.steps.append({"ts": round(time.time(), 2), "kind": kind, "detail": detail[:160]})
        if len(self.steps) > 20:
            self.steps = self.steps[-20:]
        skydive_runner._update_state(
            active=self.active or kind in ("observing", "thinking", "acting"),
            mode=self.mode,
            target_app=self.target_window,
            last_action=detail[:120],
        )

    def get_state(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "agent": "dimitrescu",
            "mode": self.mode,
            "current_goal": self.current_goal,
            "target_window": self.target_window,
            "uia_count": self.last_uia_count,
            "last_action": self.last_action,
            "steps": list(self.steps[-10:]),
            "pending_confirm": self.pending_confirm,
            "kill_switch_stopped": skydive_kill_switch.stopped,
        }

    async def start_session(self) -> Dict[str, Any]:
        skydive_kill_switch.reset()
        self.active = True
        self.started_at = time.time()
        self.pending_confirm = None
        self.steps = []
        self.mode = "observing"
        uia = await asyncio.to_thread(collect_uia_elements, 65, 16, 850)
        self.target_window = str(uia.get("window_title") or "Desktop")
        self.last_uia_count = int(uia.get("count") or 0)
        self.mode = "listening"
        self._push_step(
            "listening",
            f"Skydive Live ON — observing '{self.target_window}' ({self.last_uia_count} live controls)",
        )
        return self.get_state()

    def stop_session(self, reason: str = "Skydive Live stopped.") -> Dict[str, Any]:
        skydive_kill_switch.trigger(reason)
        self.active = False
        self.pending_confirm = None
        self.current_goal = ""
        self.mode = "stopped"
        self._push_step("stopped", reason)
        skydive_runner._update_state(active=False, mode="idle", target_app="", last_action=reason)
        return self.get_state()

    async def _ask_planner(self, goal: str, digest: str, history: List[str]) -> Optional[Dict[str, Any]]:
        pm = self._get_pm()
        if pm is None:
            return None
        from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role

        hist_txt = "\n".join(f"  {i+1}. {h}" for i, h in enumerate(history[-6:])) or "  (none yet)"
        user_msg = (
            f"User goal: {goal}\n\n"
            f"Actions taken so far:\n{hist_txt}\n\n"
            f"Current LIVE screen state (direct UIA, no screenshot):\n{digest}\n\n"
            "Return the single next JSON action."
        )
        req = GenerationRequest(
            messages=[
                Message(role=Role.SYSTEM, content=_SYSTEM_PROMPT),
                Message(role=Role.USER, content=user_msg),
            ],
            temperature=0.0,
            max_tokens=1200,
            cognitive_domain=CognitiveDomain.REFLEX,
            json_mode=True,
            timeout=10.0,
            retry_count=0,
        )
        try:
            resp = await pm.generate(req)
            parsed = _parse_json_action(resp.content or "")
            if parsed is None:
                app_logger.warning(f"[SkydiveLive] Non-JSON planner output ({resp.provider_used}/{resp.model_used}): {repr((resp.content or '')[:200])}")
            return parsed
        except Exception as exc:
            app_logger.warning(f"[SkydiveLive] Planner LLM notice: {exc}")
            return None

    def _run_atomic_action(self, act: Dict[str, Any], uia: Dict[str, Any], approved: bool, goal: str = "") -> Tuple[str, str]:
        """Execute one validated LLM action. Returns (outcome_kind, message)."""
        kind = str(act.get("action") or "").lower().strip()
        els = uia.get("elements") or []

        if kind == "focus_window":
            ok, msg = focus_window_by_title(str(act.get("title") or ""))
            return ("ok" if ok else "err", msg)

        if kind == "open_app":
            app_name = str(act.get("app") or "").strip()
            ok, msg = skydive_runner._open_app_verified(app_name)
            return ("ok" if ok else "err", msg)

        if kind == "open_url":
            url = str(act.get("url") or "").strip()
            if not re.match(r"^https?://", url, flags=re.I):
                return ("err", f"Blocked non-http URL: {url}")
            if not _is_url_grounded(url, goal):
                app_logger.warning(f"[SkydiveLive] Blocked ungrounded planner URL {url!r} for goal {goal!r}")
                return ("err", f"Refused unrequested URL '{url}'. Only open known sites or domains the user explicitly named.")
            in_cur = bool(act.get("in_current_tab", False))
            ok, msg = skydive_runner._open_url_in_browser(
                url,
                browser_name=str(act.get("browser") or ""),
                in_current_tab=in_cur,
            )
            return ("ok" if ok else "err", msg)

        if kind == "download_app":
            ok, msg = skydive_runner._open_download_in_browser(
                str(act.get("app") or ""),
                browser_name=str(act.get("browser") or ""),
            )
            return ("ok" if ok else "err", msg)

        if kind == "click_ref":
            ref_id = str(act.get("ref_id") or "").strip()
            hit = next((e for e in els if e.get("ref_id") == ref_id), None)
            if not hit:
                return ("err", f"Element {ref_id} is no longer on screen.")
            if hit.get("is_password"):
                return ("blocked", "Blocked: password field cannot be clicked automatically.")
            lbl = str(hit.get("name") or "")
            # Guard: never fall back to Brave's Address bar when searching inside WhatsApp or YouTube!
            goal_low = (goal or "").lower()
            if (
                "address and search bar" in lbl.lower()
                and any(app in goal_low for app in ("whatsapp", "youtube", "chat", "contact"))
                and not any(nav in goal_low for nav in ("open url", "go to ", "open https", ".com", ".new", "new tab"))
            ):
                return ("err", "Do not click the browser Address and search bar for in-page WhatsApp/YouTube searches; wait for the page search box.")
            gate = evaluate_gui_command(f"click {lbl}", target_element_name=lbl, target_is_password=bool(hit.get("is_password")))
            if gate.verdict == "deny":
                return ("blocked", gate.reason)
            if gate.verdict == "confirm" and not approved:
                return ("confirm", gate.reason)
            cx, cy = hit["center"]
            msg = skydive_runner.input_driver.click_xy(int(cx), int(cy))
            return ("ok", f"{msg} on {ref_id} '{lbl}'")

        if kind == "type_text":
            txt = str(act.get("text") or "")
            if not txt:
                return ("err", "Empty text.")
            if bool(act.get("replace", False)):
                skydive_runner.input_driver.press_combo("ctrl+a")
                time.sleep(0.08)
                skydive_runner.input_driver.press_combo("backspace")
                time.sleep(0.08)
            msg = skydive_runner.input_driver.type_text(txt)
            return ("ok", msg)

        if kind == "press_combo":
            combo = str(act.get("combo") or "").strip().lower()
            gate = evaluate_gui_command(f"press {combo}")
            if gate.verdict == "deny":
                return ("blocked", gate.reason)
            if gate.verdict == "confirm" and not approved:
                return ("confirm", gate.reason)
            msg = skydive_runner.input_driver.press_combo(combo)
            return ("ok", msg)

        if kind == "scroll":
            direction = "up" if str(act.get("direction") or "down").lower() == "up" else "down"
            notches = max(1, min(20, int(act.get("notches") or 5)))
            msg = skydive_runner.input_driver.scroll(direction=direction, notches=notches)
            return ("ok", msg)

        if kind == "wait":
            secs = max(0.2, min(3.0, float(act.get("seconds") or 0.8)))
            time.sleep(secs)
            return ("ok", f"Waited {secs:.1f}s.")

        return ("err", f"Unsupported action '{kind}'.")

    async def _understand_instruction(self, goal: str, active_window: str) -> Optional[Dict[str, Any]]:
        """Fast LLM intent normalizer that rescues clipped/noisy spoken phrases before GUI planning."""
        pm = self._get_pm()
        if pm is None:
            return None
        from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role

        req = GenerationRequest(
            messages=[
                Message(role=Role.SYSTEM, content=_INTENT_NORMALIZER_PROMPT),
                Message(
                    role=Role.USER,
                    content=f"Active window: {active_window or 'Desktop'}\nSpoken command: {goal}",
                ),
            ],
            temperature=0.0,
            max_tokens=220,
            cognitive_domain=CognitiveDomain.REFLEX,
            json_mode=True,
            timeout=5.0,
            retry_count=0,
        )
        try:
            resp = await pm.generate(req)
            parsed = _parse_json_action(resp.content or "")
            return parsed if isinstance(parsed, dict) and parsed.get("intent") else None
        except Exception as exc:
            app_logger.debug(f"[SkydiveLive] Intent normalizer skipped: {exc}")
            return None

    async def _try_google_forms_gemini_create(self, goal: str, uia: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Fast reliable workflow: click Google Forms' built-in 'Help me create a form' Gemini button and submit prompt."""
        low = goal.lower()
        win_low = str(uia.get("window_title") or "").lower()
        if "google forms" not in win_low:
            return None
        if not any(k in low for k in ("survey", "form", "quiz", "questions", "question", "gemini")):
            return None
        if not any(v in low for v in ("create", "make", "build", "generate", "use gemini", "add 5", "add 6", "add 7", "add 8", "add 9", "add 10")):
            return None
        if "publish" in low or "send" in low:
            return None

        # Build a clean prompt for Google Forms' built-in Gemini generator
        prompt = re.sub(
            r"\b(?:by\s+using\s+gemini|using\s+gemini|here\s+in\s+google\s+forms|in\s+google\s+forms|on\s+google\s+forms|with\s+gemini)\b",
            "",
            goal,
            flags=re.IGNORECASE,
        )
        prompt = " ".join(prompt.split()).strip(" .")
        if len(prompt) < 10:
            prompt = "Create a 7-question multiple choice survey about the latest tech news"

        def _find_prompt_box(elements: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
            # Google Forms Gemini input is a ComboBox ("Describe the form or quiz you want to create..."), NOT always Edit!
            hit = next(
                (
                    e
                    for e in elements
                    if e.get("role") in ("ComboBox", "Edit", "Document")
                    and any(
                        k in str(e.get("name") or "").lower()
                        for k in (
                            "describe the form",
                            "describe",
                            "quiz you want to create",
                            "prompt",
                            "tell gemini",
                            "what do you want",
                        )
                    )
                ),
                None,
            )
            if hit:
                return hit
            return next(
                (
                    e
                    for e in reversed(elements)
                    if e.get("role") in ("ComboBox", "Edit")
                    and not any(skip in str(e.get("name") or "").lower() for skip in ("address", "document title", "form title", "option", "question"))
                ),
                None,
            )

        actions_done: List[str] = []
        dlg_els = uia.get("elements") or []
        prompt_box = _find_prompt_box(dlg_els)

        # If the Gemini modal isn't open yet, click "Help me create a form" first
        if not prompt_box:
            gem_btn = next(
                (
                    e
                    for e in dlg_els
                    if "help me create a form" in str(e.get("name") or "").lower()
                    or (e.get("role") == "Button" and "help me create" in str(e.get("name") or "").lower())
                ),
                None,
            )
            if not gem_btn:
                return None
            cx, cy = gem_btn["center"]
            self.mode = "acting"
            self._push_step("acting", f"Clicking 'Help me create a form' ({gem_btn['ref_id']})")
            await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(cx), int(cy))
            actions_done.append(f"click:{gem_btn['ref_id']}")
            await asyncio.sleep(1.3)
            dlg = await asyncio.to_thread(collect_uia_elements, 150, 26, 2200, "Brave")
            dlg_els = dlg.get("elements") or []
            prompt_box = _find_prompt_box(dlg_els)
            if not prompt_box:
                return None

        px, py = prompt_box["center"]
        self.mode = "acting"
        self._push_step("acting", f"Focusing Gemini input ({prompt_box['ref_id']} {prompt_box['role']})")
        await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(px), int(py))
        await asyncio.sleep(0.18)
        # Replace any pre-filled template card text cleanly before typing user's prompt!
        await asyncio.to_thread(skydive_runner.input_driver.press_combo, "ctrl+a")
        await asyncio.sleep(0.08)
        await asyncio.to_thread(skydive_runner.input_driver.press_combo, "backspace")
        await asyncio.sleep(0.08)

        self._push_step("acting", f"Typing Gemini prompt: {prompt[:60]}")
        await asyncio.to_thread(skydive_runner.input_driver.type_text, prompt)
        actions_done.append(f"type_prompt:{prompt[:40]}")
        await asyncio.sleep(0.45)

        dlg2 = await asyncio.to_thread(collect_uia_elements, 150, 26, 2200, "Brave")
        create_btn = next(
            (
                e
                for e in (dlg2.get("elements") or [])
                if e.get("role") == "Button" and str(e.get("name") or "").strip().lower() in ("create", "generate", "submit")
            ),
            None,
        )
        if create_btn:
            bx, by = create_btn["center"]
            self._push_step("acting", f"Clicking '{create_btn['name']}' ({create_btn['ref_id']})")
            await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(bx), int(by))
            actions_done.append(f"click:{create_btn['ref_id']}")
        else:
            await asyncio.to_thread(skydive_runner.input_driver.press_combo, "enter")
            actions_done.append("press:enter")

        # Poll up to ~18s for Gemini to finish generating preview and expose the "Create form" / "Insert" button
        inserted = False
        after = dlg2
        for _ in range(9):
            await asyncio.sleep(2.0)
            after = await asyncio.to_thread(collect_uia_elements, 150, 26, 2200, "Brave")
            ins_btn = next(
                (
                    e
                    for e in (after.get("elements") or [])
                    if e.get("role") == "Button"
                    and str(e.get("name") or "").strip().lower()
                    in ("create form", "insert", "insert form", "use this form", "add to form", "insert questions")
                ),
                None,
            )
            if ins_btn:
                ix, iy = ins_btn["center"]
                self._push_step("acting", f"Clicking '{ins_btn['name']}' ({ins_btn['ref_id']})")
                await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(ix), int(iy))
                actions_done.append(f"click:{ins_btn['ref_id']}")
                inserted = True
                break

        self.target_window = str(after.get("window_title") or self.target_window)
        self.last_uia_count = int(after.get("count") or 0)
        summary = (
            f"Created and inserted Google Form survey for '{prompt}'."
            if inserted
            else f"Typed prompt and triggered Google Forms Gemini for '{prompt}'."
        )
        spoken = "Survey created and inserted." if inserted else "Gemini is building your survey."
        self.mode = "listening" if self.active else "idle"
        self._push_step("done", summary)
        return {
            "ok": True,
            "status": "completed",
            "summary": summary,
            "spoken_summary": spoken,
            "actions": actions_done,
            "fast_path": True,
            **self.get_state(),
        }

    async def run_instruction(
        self,
        instruction: str,
        *,
        max_steps: int = 10,
        approved: bool = False,
        allow_fast_path: bool = True,
    ) -> Dict[str, Any]:
        """Run one spoken or typed Skydive directive using fast-path + closed-loop live UIA AI."""
        goal = (instruction or "").strip()
        if not goal or len(re.sub(r"[^a-zA-Z0-9\u0900-\u097F]", "", goal)) < 2:
            return {"ok": False, "status": "empty", "summary": "", "spoken_summary": "", **self.get_state()}

        if _is_stop_phrase(goal):
            st = self.stop_session("Stopped by voice command.")
            return {"ok": True, "status": "stopped", "summary": "Skydive Live turned off.", **st}

        # 0. Handle spoken Approve / Cancel when a confirmation prompt is waiting!
        if self.pending_confirm and not approved:
            q_ap = _normalize_confirm_text(goal)
            if _CANCEL_RE.match(q_ap):
                self.pending_confirm = None
                self.mode = "listening" if self.active else "idle"
                self._push_step("info", "Cancelled pending action.")
                return {
                    "ok": False,
                    "status": "cancelled",
                    "summary": "Cancelled.",
                    "spoken_summary": "Cancelled.",
                    "actions": [],
                    **self.get_state(),
                }
            if _APPROVE_RE.match(q_ap):
                pending = dict(self.pending_confirm)
                self.pending_confirm = None
                p_action = pending.get("action")
                # Freefall-style exact action replay with TARGET_NOT_IN_FRONT verification!
                if isinstance(p_action, dict) and p_action.get("kind") == "press_combo":
                    tgt = str(p_action.get("target_window") or self.last_target_window or "Brave")
                    combo = str(p_action.get("combo") or "").lower().strip()
                    spoken_ok = str(p_action.get("spoken_done") or "Done.")
                    ok_f, f_msg = await asyncio.to_thread(focus_window_by_title, tgt)
                    in_front = await asyncio.to_thread(is_foreground_process, tgt)
                    if not ok_f or not in_front:
                        msg_nf = f"Could not bring {tgt} to front; nothing was executed."
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("error", msg_nf)
                        return {
                            "ok": False,
                            "status": "failed",
                            "summary": msg_nf,
                            "spoken_summary": f"Couldn't switch to {tgt}.",
                            "actions": [],
                            **self.get_state(),
                        }
                    await asyncio.sleep(0.12)
                    p_msg = await asyncio.to_thread(skydive_runner.input_driver.press_combo, combo)
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", f"{spoken_ok} ({combo} on {tgt})")
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": f"{p_msg} on {tgt}.",
                        "spoken_summary": spoken_ok,
                        "actions": [f"focus_window:{tgt}", f"press_combo:{combo}"],
                        "fast_path": True,
                        **self.get_state(),
                    }
                pending_goal = str(pending.get("goal") or "")
                if pending_goal:
                    return await self.run_instruction(
                        pending_goal,
                        max_steps=max_steps,
                        approved=True,
                        allow_fast_path=allow_fast_path,
                    )

        async with self._lock:
            skydive_kill_switch.reset()
            saved_pending = self.pending_confirm
            self.current_goal = goal
            if approved:
                self.pending_confirm = None
            clean_goal = _normalize_hinglish_skydive(_repair_stt_homophones(skydive_runner._normalize_gui_instruction(goal)))

            gate = evaluate_gui_command(clean_goal)
            if gate.verdict == "deny":
                self.mode = "listening" if self.active else "idle"
                self._push_step("blocked", gate.reason)
                return {"ok": False, "status": "blocked", "summary": gate.reason, "spoken_summary": "That action is blocked.", **self.get_state()}
            if gate.verdict == "confirm" and not approved:
                rw = list(gate.matched_risk_words)
                spoken_cf = _format_confirm_spoken(rw)
                reason_cf = (
                    f"{gate.reason} Say 'send it' to let me send directly, or 'I will send' / 'leave it' to keep control."
                    if any(str(w).lower().startswith(("send", "repl", "forward")) for w in rw)
                    else gate.reason
                )
                self.pending_confirm = {"goal": goal, "reason": reason_cf, "risk_words": rw}
                self.mode = "awaiting_approval"
                self._push_step("confirm", reason_cf)
                return {
                    "ok": False,
                    "status": "awaiting_approval",
                    "summary": reason_cf,
                    "spoken_summary": spoken_cf,
                    "needs_confirm": self.pending_confirm,
                    **self.get_state(),
                }

            # 0. Instant live direct-UIA observation (zero screenshots!)
            if re.fullmatch(r"(?:skydive\s+)?(?:observe|observe\s+screen|what(?:'s|\s+is)\s+on\s+(?:my\s+)?screen|see\s+(?:my\s+)?screen|read\s+screen)", clean_goal.lower()):
                self.mode = "observing"
                open_wins = await asyncio.to_thread(list_visible_windows, 12)
                uia = await asyncio.to_thread(collect_uia_elements, 65, 16, 850)
                self.target_window = str(uia.get("window_title") or "Desktop")
                self.last_uia_count = int(uia.get("count") or 0)
                sample_names = [str(e.get("name") or "") for e in (uia.get("elements") or []) if e.get("name")][:6]
                summary = (
                    f"Seeing '{self.target_window}' live with {self.last_uia_count} controls"
                    + (f" (including {', '.join(sample_names[:4])})." if sample_names else ".")
                )
                self.mode = "listening" if self.active else "idle"
                self._push_step("done", summary)
                return {
                    "ok": True,
                    "status": "completed",
                    "summary": summary,
                    "spoken_summary": _to_spoken(summary),
                    "open_windows": [w["title"] for w in open_wins],
                    "sample_elements": sample_names,
                    "fast_path": True,
                    **self.get_state(),
                }

            # 0a. Instant site open ("open youtube in brave", "open google forms in this tab", "forms in this type")
            site_hit = _resolve_site_ex(clean_goal)
            if site_hit is not None:
                lbl, url, browser_q, in_cur_tab = site_hit
                ok_s, s_msg = await asyncio.to_thread(
                    skydive_runner._open_url_in_browser,
                    url,
                    browser_q,
                    in_current_tab=in_cur_tab,
                )
                spoken_s = (f"Opened {lbl} here." if in_cur_tab else f"Opened {lbl}.") if ok_s else f"Couldn't open {lbl}."
                self.mode = "listening" if self.active else "idle"
                self._push_step("done" if ok_s else "error", spoken_s)
                return {
                    "ok": ok_s,
                    "status": "completed" if ok_s else "failed",
                    "summary": s_msg,
                    "spoken_summary": spoken_s,
                    "actions": [f"{'navigate_tab' if in_cur_tab else 'open_url'}:{url}"],
                    "fast_path": True,
                    **self.get_state(),
                }

            # 0a-doc. Autonomous Document Practical Engine (reads .docx/.txt/.md from Downloads/Documents & executes!)
            if allow_fast_path and re.search(
                r"\b(?:practical|assignment|pivot[_\s]+table|amp|docx)\b",
                clean_goal.lower(),
            ) and re.search(
                r"\b(?:run|do|perform|execute|complete|make|build|solve|start)\b",
                clean_goal.lower(),
            ):
                from backend.skydive.doc_practical import execute_document_practical, find_practical_document

                matched_doc = await asyncio.to_thread(find_practical_document, clean_goal)
                if matched_doc is not None:
                    self.mode = "acting"
                    self._push_step("acting", f"Running practical '{matched_doc.name}'...")
                    p_res = await execute_document_practical(
                        clean_goal,
                        provider_manager=self._get_pm(),
                        open_output=True,
                        explicit_doc_path=str(matched_doc),
                    )
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done" if p_res.ok else "error", p_res.summary)
                    return {
                        "ok": p_res.ok,
                        "status": "completed" if p_res.ok else "failed",
                        "summary": p_res.summary,
                        "spoken_summary": _to_spoken(p_res.summary, "Practical complete." if p_res.ok else "Practical failed."),
                        "artifacts": p_res.artifacts,
                        "verification_notes": p_res.verification_notes,
                        "actions": [f"doc_practical:{matched_doc.name}"],
                        "fast_path": True,
                        **self.get_state(),
                    }

            # 0a-2. Instant YouTube / Google / Brave search fast-path ("search bbs gta 6 in youtube")
            search_hit = _resolve_search_from_text(clean_goal, self.target_window)
            if search_hit is not None:
                s_lbl, s_url, s_browser = search_hit
                in_cur_sr = bool(_CURRENT_TAB_RE.search(clean_goal)) and "new tab" not in clean_goal.lower()
                ok_sr, sr_msg = await asyncio.to_thread(
                    skydive_runner._open_url_in_browser,
                    s_url,
                    s_browser,
                    in_current_tab=in_cur_sr,
                )
                spoken_sr = f"Searched {s_lbl}." if ok_sr else f"Couldn't search {s_lbl}."
                self.mode = "listening" if self.active else "idle"
                self._push_step("done" if ok_sr else "error", spoken_sr)
                return {
                    "ok": ok_sr,
                    "status": "completed" if ok_sr else "failed",
                    "summary": sr_msg,
                    "spoken_summary": spoken_sr,
                    "actions": [f"search:{s_url}"],
                    "fast_path": True,
                    **self.get_state(),
                }

            # 0a-3. Deterministic browser tab actions (uses last_target_window / Brave + TARGET_NOT_IN_FRONT guard!)
            g_tab = re.sub(r"\s+", " ", clean_goal.lower().strip(" .!?"))
            if re.match(r"^(?:please\s+|can\s+you\s+)?(?:close\s+(?:this|the|current|active)?\s*tab|(?:ye\s+|is\s+)?tab\s+band\s+kar(?:o|do)?)$", g_tab):
                tab_target = self.last_target_window or "Brave"
                if not approved:
                    self.pending_confirm = {
                        "goal": goal,
                        "reason": f"Confirmation required before closing the active tab in {tab_target} (ctrl+w).",
                        "risk_words": ["ctrl+w"],
                        "action": {
                            "kind": "press_combo",
                            "combo": "ctrl+w",
                            "target_window": tab_target,
                            "spoken_done": "Tab closed.",
                        },
                    }
                    self.mode = "awaiting_approval"
                    self._push_step("confirm", self.pending_confirm["reason"])
                    return {
                        "ok": False,
                        "status": "awaiting_approval",
                        "summary": self.pending_confirm["reason"],
                        "spoken_summary": "Say yes to close this tab.",
                        "needs_confirm": self.pending_confirm,
                        **self.get_state(),
                    }
                ok_f, _ = await asyncio.to_thread(focus_window_by_title, tab_target)
                if not ok_f or not await asyncio.to_thread(is_foreground_process, tab_target):
                    msg_nf = f"Could not bring {tab_target} to front; nothing was closed."
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("error", msg_nf)
                    return {"ok": False, "status": "failed", "summary": msg_nf, "spoken_summary": f"Couldn't switch to {tab_target}.", **self.get_state()}
                await asyncio.sleep(0.12)
                await asyncio.to_thread(skydive_runner.input_driver.press_combo, "ctrl+w")
                self.mode = "listening" if self.active else "idle"
                self._push_step("done", f"Tab closed in {tab_target}.")
                return {
                    "ok": True,
                    "status": "completed",
                    "summary": f"Closed active tab in {tab_target}.",
                    "spoken_summary": "Tab closed.",
                    "actions": [f"focus_window:{tab_target}", "press_combo:ctrl+w"],
                    "fast_path": True,
                    **self.get_state(),
                }

            _tab_shortcuts = (
                (r"^(?:open\s+)?(?:a\s+)?(?:new|naya)\s+tab(?:\s+(?:in|on)\s+(brave|chrome|edge))?$", "ctrl+t", "Opened a new tab."),
                (r"^(?:reopen|restore|undo\s+close)\s+(?:the\s+|last\s+)?tab$", "ctrl+shift+t", "Reopened tab."),
                (r"^(?:next|agla)\s+tab$", "ctrl+tab", "Next tab."),
                (r"^(?:previous|prev|pichla)\s+tab$", "ctrl+shift+tab", "Previous tab."),
                (r"^(?:reload|refresh)(?:\s+(?:this\s+|the\s+)?(?:tab|page))?$", "ctrl+r", "Reloaded."),
                (r"^(?:go\s+back|back\s+page)$", "alt+left", "Went back."),
                (r"^(?:go\s+forward|forward\s+page)$", "alt+right", "Went forward."),
            )
            for t_pat, t_combo, t_spoken in _tab_shortcuts:
                m_ts = re.match(t_pat, g_tab)
                if m_ts:
                    req_br = (m_ts.group(1) if m_ts.lastindex else "") or ""
                    tab_target = req_br.title() if req_br else (self.last_target_window or "Brave")
                    ok_f, _ = await asyncio.to_thread(focus_window_by_title, tab_target)
                    if not ok_f or not await asyncio.to_thread(is_foreground_process, tab_target):
                        msg_nf = f"Could not bring {tab_target} to front."
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("error", msg_nf)
                        return {"ok": False, "status": "failed", "summary": msg_nf, "spoken_summary": f"Couldn't switch to {tab_target}.", **self.get_state()}
                    await asyncio.sleep(0.12)
                    await asyncio.to_thread(skydive_runner.input_driver.press_combo, t_combo)
                    self.last_target_window = tab_target
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", t_spoken)
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": f"{t_spoken} ({t_combo} on {tab_target})",
                        "spoken_summary": t_spoken,
                        "actions": [f"focus_window:{tab_target}", f"press_combo:{t_combo}"],
                        "fast_path": True,
                        **self.get_state(),
                    }

            # 0b. Instant direct browser tab switch ("Now can you switch to YouTube tab open in Brave.", "go to WhatsApp tab")
            tab_req = _extract_tab_switch(clean_goal)
            if tab_req is not None:
                tab_query, tab_br = tab_req
                target_br = tab_br.title() if tab_br else (self.last_target_window if (self.last_target_window or "").lower() in ("brave", "chrome", "edge") else "Brave")
                ok_tb, tb_msg = await asyncio.to_thread(switch_browser_tab, tab_query, target_br)
                if ok_tb:
                    self.last_target_window = target_br
                    tab_lbl = _KNOWN_SITES[tab_query][0] if tab_query in _KNOWN_SITES else tab_query.title()
                    self.target_window = f"{tab_lbl} - {target_br}"
                    self.mode = "listening" if self.active else "idle"
                    spoken_tb = f"Switched to {tab_lbl} tab." if len(tab_lbl) <= 22 else _to_spoken(tb_msg, "Switched tab.")
                    self._push_step("done", tb_msg)
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": tb_msg,
                        "spoken_summary": spoken_tb,
                        "actions": [f"switch_tab:{tab_query}"],
                        "fast_path": True,
                        **self.get_state(),
                    }

            # 0b-1. Instant direct window switch ("switch to brave", "now can you switch to brave window", "bring brave to front")
            m_switch = re.match(
                r"^(?:(?:now|ok|okay|alright|so|and|then|hey|well|please)[,\s]+)*(?:can\s+you\s+|could\s+you\s+|would\s+you\s+|please\s+)?(?:switch\s+(?:to|over\s+to)|focus(?:\s+on)?|go\s+to|show|bring(?:\s+up)?|alt\s*tab\s+to)\s+(?:the\s+|my\s+)?([a-z0-9 ._-]{2,32}?)(?:\s+(?:tab|window|app|browser))?(?:\s+to\s+(?:the\s+)?front)?$",
                clean_goal.lower().strip(" .!?"),
            )
            if not m_switch:
                m_switch = re.match(
                    r"^(brave|chrome|edge|notepad|calculator|calc|vscode|vs\s+code|blender|explorer|terminal|spotify|discord|telegram)\s+(?:window|tab)$",
                    clean_goal.lower().strip(" .!?"),
                )
            if m_switch and not re.search(r"\b(?:and|then)\b", clean_goal.lower()):
                target_win = m_switch.group(1).strip()
                # If user asked for a specific browser tab (e.g. "switch to Google Forms survey form tab"), click TabItem in ~300ms!
                wants_tab = "tab" in clean_goal.lower() and not any(b == target_win for b in ("brave", "chrome", "edge", "browser"))
                if wants_tab:
                    ok_tb, tb_msg = await asyncio.to_thread(switch_browser_tab, target_win, self.last_target_window or "Brave")
                    if ok_tb:
                        self.last_target_window = self.last_target_window or "Brave"
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("done", tb_msg)
                        return {
                            "ok": True,
                            "status": "completed",
                            "summary": tb_msg,
                            "spoken_summary": _to_spoken(tb_msg, "Switched tab."),
                            "actions": [f"switch_tab:{target_win}"],
                            "fast_path": True,
                            **self.get_state(),
                        }
                ok_sw, sw_msg = await asyncio.to_thread(focus_window_by_title, target_win)
                if ok_sw:
                    if not any(k in target_win for k in ("ada", "nova", "electron")):
                        _app_m = re.search(r"'\s*\[([^\]]+)\]", sw_msg)
                        self.last_target_window = _app_m.group(1).strip() if _app_m else target_win.title()
                    uia = await asyncio.to_thread(collect_uia_elements, 65, 16, 650)
                    self.target_window = str(uia.get("window_title") or target_win)
                    self.last_uia_count = int(uia.get("count") or 0)
                    summary = f"{sw_msg} Now seeing {self.last_uia_count} live controls."
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", summary)
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": summary,
                        "spoken_summary": _to_spoken(sw_msg, "Switched."),
                        "actions": [f"focus_window:{target_win}"],
                        "fast_path": True,
                        **self.get_state(),
                    }
                # Fallback: try matching open browser TabItem even without the word "tab"!
                ok_tb2, tb2_msg = await asyncio.to_thread(switch_browser_tab, target_win, self.last_target_window or "Brave")
                if ok_tb2:
                    self.last_target_window = self.last_target_window or "Brave"
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", tb2_msg)
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": tb2_msg,
                        "spoken_summary": _to_spoken(tb2_msg, "Switched tab."),
                        "actions": [f"switch_tab:{target_win}"],
                        "fast_path": True,
                        **self.get_state(),
                    }

            # 0b-2. Direct Google Forms "Create form" preview button click (NEVER re-type "Create Form" into Gemini!)
            if re.match(r"^(?:click\s+)?(?:create\s+form|insert\s+form|use\s+this\s+form|add\s+to\s+form)(?:\s+(?:and|then)\s+.+)?$", clean_goal.lower().strip(" .!?")):
                await asyncio.to_thread(focus_window_by_title, "Google Forms")
                f_uia = await asyncio.to_thread(collect_uia_elements, 150, 26, 2200, "Google Forms")
                cf_btn = next(
                    (
                        e
                        for e in (f_uia.get("elements") or [])
                        if e.get("role") == "Button"
                        and str(e.get("name") or "").strip().lower() in ("create form", "insert", "insert form", "use this form", "add to form")
                    ),
                    None,
                )
                if cf_btn:
                    bx, by = cf_btn["center"]
                    self.mode = "acting"
                    self._push_step("acting", f"Clicking '{cf_btn['name']}' ({cf_btn['ref_id']})")
                    await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(bx), int(by))
                    await asyncio.sleep(1.5)
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", "Created the form from Gemini preview.")
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": f"Clicked '{cf_btn['name']}' to insert the generated form.",
                        "spoken_summary": "Form created.",
                        "actions": [f"click:{cf_btn['ref_id']}:{cf_btn['name']}"],
                        "fast_path": True,
                        **self.get_state(),
                    }

            # 0b-4. Direct Google Forms 2-step "Copy responder link" popup helper (verifies clipboard!)
            if allow_fast_path and re.search(r"\bcopy\s+(?:the\s+)?(?:responder\s+|form\s+|share\s+)?link\b", clean_goal.lower()):
                ok_fg, _ = await asyncio.to_thread(focus_window_by_title, "Google Forms")
                if ok_fg:
                    icon_btn = await asyncio.to_thread(
                        find_control_by_name,
                        "Google Forms",
                        ("Copy responder link", "Share"),
                        ("Button",),
                        2500,
                        26,
                        True,
                    )
                    if icon_btn:
                        ix, iy = icon_btn["center"]
                        self.mode = "acting"
                        self._push_step("acting", f"Clicking '{icon_btn['name']}' @({ix},{iy})")
                        await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(ix), int(iy))
                        await asyncio.sleep(0.75)
                        actions_cp = [f"click:{icon_btn['name']}@({ix},{iy})"]
                        inner_copy = await asyncio.to_thread(
                            find_control_by_name,
                            "Google Forms",
                            ("Copy", "Copy link"),
                            ("Button",),
                            2500,
                            26,
                            True,
                        )
                        if inner_copy and inner_copy["center"] != icon_btn["center"]:
                            cx2, cy2 = inner_copy["center"]
                            self._push_step("acting", f"Clicking popup '{inner_copy['name']}' @({cx2},{cy2})")
                            await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(cx2), int(cy2))
                            actions_cp.append(f"click:CopyPopup@({cx2},{cy2})")
                            await asyncio.sleep(0.35)
                        copied_ok = False
                        try:
                            import pyperclip

                            clip_val = str(pyperclip.paste() or "")
                            copied_ok = ("forms.gle" in clip_val or "docs.google.com/forms" in clip_val)
                        except Exception:
                            copied_ok = False
                        self.mode = "listening" if self.active else "idle"
                        sp_cp = "Link copied." if copied_ok else "Opened link popup."
                        self._push_step("done", sp_cp)
                        return {
                            "ok": True,
                            "status": "completed",
                            "summary": "Copied Google Forms responder link to clipboard." if copied_ok else "Clicked Copy responder link icon.",
                            "spoken_summary": sp_cp,
                            "clipboard_verified": copied_ok,
                            "actions": actions_cp,
                            "fast_path": True,
                            **self.get_state(),
                        }

            # 0b-3. Direct Google Forms Publish workflow (ONLY after human approval: approved=True!)
            if allow_fast_path and approved and re.search(r"\bpublish\b", clean_goal.lower()):
                ok_fg, _ = await asyncio.to_thread(focus_window_by_title, "Google Forms")
                if ok_fg:
                    pub_btn = await asyncio.to_thread(
                        find_control_by_name,
                        "Google Forms",
                        ("Publish",),
                        ("Button",),
                        2500,
                        26,
                        True,
                    )
                    if pub_btn:
                        px, py = pub_btn["center"]
                        self.mode = "acting"
                        self._push_step("acting", f"Clicking 'Publish' @({px},{py})")
                        await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(px), int(py))
                        await asyncio.sleep(1.2)
                        # Google Forms shows a 2-step confirmation modal with a second 'Publish' button
                        actions_pub = [f"click:Publish@({px},{py})"]
                        pub2 = await asyncio.to_thread(
                            find_control_by_name,
                            "Google Forms",
                            ("Publish",),
                            ("Button",),
                            2500,
                            26,
                            True,
                        )
                        if pub2 and pub2["center"] != pub_btn["center"]:
                            p2x, p2y = pub2["center"]
                            self._push_step("acting", f"Confirming modal 'Publish' @({p2x},{p2y})")
                            await asyncio.to_thread(skydive_runner.input_driver.click_xy, int(p2x), int(p2y))
                            actions_pub.append(f"click:PublishModal@({p2x},{p2y})")
                            await asyncio.sleep(1.0)
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("done", "Google Form published.")
                        return {
                            "ok": True,
                            "status": "completed",
                            "summary": "Published your Google Form.",
                            "spoken_summary": "Form published.",
                            "actions": actions_pub,
                            "fast_path": True,
                            **self.get_state(),
                        }
                    self.mode = "listening" if self.active else "idle"
                    msg_np = "Could not find the Publish button on Google Forms (check if already published)."
                    self._push_step("error", msg_np)
                    return {
                        "ok": False,
                        "status": "failed",
                        "summary": msg_np,
                        "spoken_summary": "Couldn't find Publish.",
                        "actions": [],
                        **self.get_state(),
                    }

            # 0c. Direct Google Forms Gemini builder fast-path (clicks "Help me create a form" -> types prompt -> clicks Create -> Create form!)
            # Skip when user merely said "create form" with no topic!
            has_form_topic = bool(re.search(r"\b(?:survey|quiz|about|for|questions?|tech|news|feedback|registration|order|poll)\b", clean_goal.lower()))
            if allow_fast_path and has_form_topic and any(k in clean_goal.lower() for k in ("survey", "form", "quiz", "gemini", "questions")):
                try:
                    # Focus Brave first if it's open so we read Google Forms' live UIA
                    await asyncio.to_thread(focus_window_by_title, "Google Forms")
                    forms_uia = await asyncio.to_thread(collect_uia_elements, 65, 22, 1000, "Google Forms")
                    gem_res = await self._try_google_forms_gemini_create(clean_goal, forms_uia)
                    if gem_res is not None:
                        return gem_res
                except Exception as gem_exc:
                    app_logger.debug(f"[SkydiveLive] Google Forms Gemini helper skipped: {gem_exc}")

            # 0d. Smart LLM Intent Normalizer for clipped/noisy commands before raw GUI loop
            # Skip 0d completely for clear on-screen GUI tasks so we don't burn an extra LLM round-trip!
            _is_direct_gui_task = bool(
                re.search(
                    r"\b(?:add|click|press|scroll|type|fill|insert|pick|select|choose|change|edit|customize|set|banner|header|theme|color|background|image|button|checkbox|toggle|dropdown|menu)\b",
                    clean_goal.lower(),
                )
            )
            if allow_fast_path and 1 <= len(clean_goal.split()) <= 14 and not _is_direct_gui_task:
                if len(clean_goal.split()) == 1:
                    if saved_pending:
                        self.pending_confirm = saved_pending
                        self.mode = "awaiting_approval"
                        return {
                            "ok": False,
                            "status": "awaiting_approval",
                            "summary": saved_pending["reason"],
                            "spoken_summary": "Still waiting — say yes or cancel.",
                            "needs_confirm": saved_pending,
                            "actions": [],
                            **self.get_state(),
                        }
                    q_one = f"What should I do with '{clean_goal}'?"
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("info", q_one)
                    return {
                        "ok": False,
                        "status": "needs_clarification",
                        "summary": q_one,
                        "spoken_summary": q_one,
                        "actions": [],
                        **self.get_state(),
                    }
                _open_ctx = ", ".join(_format_window_label(w) for w in (await asyncio.to_thread(list_visible_windows, 8)))
                _win_ctx = f"{self.target_window} | Open windows: {_open_ctx}" if _open_ctx else self.target_window
                norm_intent = await self._understand_instruction(clean_goal, _win_ctx)
                if norm_intent:
                    ni = str(norm_intent.get("intent") or "").lower()
                    if ni == "open_url" and re.match(r"^https?://", str(norm_intent.get("url") or ""), re.I):
                        u_url = str(norm_intent["url"])
                        if not _is_url_grounded(u_url, clean_goal):
                            app_logger.warning(f"[SkydiveLive] Blocked hallucinated URL {u_url!r} for goal {clean_goal!r}")
                            q_blk = f"I didn't recognize that site from '{clean_goal}'."
                            self.mode = "listening" if self.active else "idle"
                            self._push_step("info", q_blk)
                            return {
                                "ok": False,
                                "status": "needs_clarification",
                                "summary": q_blk,
                                "spoken_summary": "Didn't catch which site or app you meant.",
                                "actions": [],
                                **self.get_state(),
                            }
                        in_cur = bool(norm_intent.get("in_current_tab", False))
                        u_lbl = str(norm_intent.get("label") or "page")
                        u_br = str(norm_intent.get("browser") or "brave")
                        ok_u, u_msg = await asyncio.to_thread(
                            skydive_runner._open_url_in_browser,
                            u_url,
                            u_br,
                            in_current_tab=in_cur,
                        )
                        sp_u = (f"Opened {u_lbl} here." if in_cur else f"Opened {u_lbl}.") if ok_u else f"Couldn't open {u_lbl}."
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("done" if ok_u else "error", sp_u)
                        return {
                            "ok": ok_u,
                            "status": "completed" if ok_u else "failed",
                            "summary": u_msg,
                            "spoken_summary": sp_u,
                            "actions": [f"{'navigate_tab' if in_cur else 'open_url'}:{u_url}"],
                            "fast_path": False,
                            **self.get_state(),
                        }
                    if ni == "search" and norm_intent.get("query"):
                        from urllib.parse import quote_plus
                        plat = str(norm_intent.get("platform") or "brave").lower()
                        q_txt = str(norm_intent["query"]).strip()
                        in_cur = bool(norm_intent.get("in_current_tab", False))
                        if plat == "youtube":
                            s_url = f"https://www.youtube.com/results?search_query={quote_plus(q_txt)}"
                            s_lbl = "YouTube"
                        elif plat == "google":
                            s_url = f"https://www.google.com/search?q={quote_plus(q_txt)}"
                            s_lbl = "Google"
                        else:
                            s_url = f"https://search.brave.com/search?q={quote_plus(q_txt)}"
                            s_lbl = "Brave"
                        ok_s2, s2_msg = await asyncio.to_thread(
                            skydive_runner._open_url_in_browser,
                            s_url,
                            str(norm_intent.get("browser") or "brave"),
                            in_current_tab=in_cur,
                        )
                        sp_s2 = f"Searched {s_lbl}." if ok_s2 else f"Couldn't search {s_lbl}."
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("done" if ok_s2 else "error", sp_s2)
                        return {
                            "ok": ok_s2,
                            "status": "completed" if ok_s2 else "failed",
                            "summary": s2_msg,
                            "spoken_summary": sp_s2,
                            "actions": [f"search:{s_url}"],
                            "fast_path": False,
                            **self.get_state(),
                        }
                    if ni == "switch_tab" and norm_intent.get("query"):
                        tq = str(norm_intent["query"]).strip()
                        tbr = str(norm_intent.get("browser") or self.last_target_window or "Brave").strip().title()
                        if tbr.lower() not in ("brave", "chrome", "edge"):
                            tbr = "Brave"
                        ok_tb3, tb3_msg = await asyncio.to_thread(switch_browser_tab, tq, tbr)
                        if ok_tb3:
                            self.last_target_window = tbr
                            self.target_window = f"{tq.title()} - {tbr}"
                            self.mode = "listening" if self.active else "idle"
                            self._push_step("done", tb3_msg)
                            return {
                                "ok": True,
                                "status": "completed",
                                "summary": tb3_msg,
                                "spoken_summary": f"Switched to {tq.title()} tab." if len(tq) <= 20 else _to_spoken(tb3_msg, "Switched tab."),
                                "actions": [f"switch_tab:{tq}"],
                                "fast_path": False,
                                **self.get_state(),
                            }
                    if ni == "switch_window" and norm_intent.get("title"):
                        sw_title = str(norm_intent["title"]).strip()
                        # Guard: if user asked for a specific tab, never report done just by re-focusing the browser window!
                        if "tab" in clean_goal.lower() and sw_title.lower() in ("brave", "chrome", "edge", "browser"):
                            ok_tbg, tbg_msg = await asyncio.to_thread(switch_browser_tab, clean_goal, sw_title.title())
                            if ok_tbg:
                                self.last_target_window = sw_title.title()
                                self.mode = "listening" if self.active else "idle"
                                self._push_step("done", tbg_msg)
                                return {
                                    "ok": True,
                                    "status": "completed",
                                    "summary": tbg_msg,
                                    "spoken_summary": _to_spoken(tbg_msg, "Switched tab."),
                                    "actions": [f"switch_tab:{clean_goal}"],
                                    "fast_path": False,
                                    **self.get_state(),
                                }
                        ok_sw2, sw2_msg = await asyncio.to_thread(focus_window_by_title, sw_title)
                        if ok_sw2:
                            if not any(k in sw_title.lower() for k in ("ada", "nova", "electron")):
                                _app_m2 = re.search(r"'\s*\[([^\]]+)\]", sw2_msg)
                                self.last_target_window = _app_m2.group(1).strip() if _app_m2 else sw_title.title()
                            sp_sw2 = _to_spoken(sw2_msg, "Switched.")
                            self.mode = "listening" if self.active else "idle"
                            self._push_step("done", sp_sw2)
                            return {
                                "ok": True,
                                "status": "completed",
                                "summary": sw2_msg,
                                "spoken_summary": sp_sw2,
                                "actions": [f"focus_window:{sw_title}"],
                                "fast_path": False,
                                **self.get_state(),
                            }
                    if ni == "clarify" and norm_intent.get("question"):
                        q_msg = str(norm_intent["question"]).strip()
                        # Preserve any active approval prompt so stray noise never wipes "Say yes to publish"!
                        if saved_pending:
                            self.pending_confirm = saved_pending
                            self.mode = "awaiting_approval"
                            return {
                                "ok": False,
                                "status": "awaiting_approval",
                                "summary": saved_pending["reason"],
                                "spoken_summary": f"Still waiting — say yes or cancel.",
                                "needs_confirm": saved_pending,
                                "actions": [],
                                **self.get_state(),
                            }
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("info", q_msg)
                        return {
                            "ok": False,
                            "status": "needs_clarification",
                            "summary": q_msg,
                            "spoken_summary": q_msg[:90],
                            "actions": [],
                            **self.get_state(),
                        }
                    if ni == "forms_create" and norm_intent.get("prompt"):
                        await asyncio.to_thread(focus_window_by_title, "Google Forms")
                        forms_uia = await asyncio.to_thread(collect_uia_elements, 150, 26, 2200, "Google Forms")
                        gem_res = await self._try_google_forms_gemini_create(str(norm_intent["prompt"]), forms_uia)
                        if gem_res is not None:
                            return gem_res
                    if ni == "gui" and norm_intent.get("command"):
                        clean_goal = str(norm_intent["command"]).strip()

            # 1. Instant <1ms deterministic fast-path (pass clean_goal so Hinglish normalizations like 'neeche scroll karo' -> 'scroll down 5' hit 0ms!)
            if allow_fast_path:
                fast = await asyncio.to_thread(skydive_runner.execute_gui_command, clean_goal)
                if fast.get("ok") or fast.get("status") in ("blocked", "awaiting_approval"):
                    self.mode = "listening" if self.active else "idle"
                    msg = str(fast.get("summary") or fast.get("reason") or "Done.")
                    self._push_step("done" if fast.get("ok") else fast.get("status", "info"), msg)
                    return {
                        "ok": bool(fast.get("ok")),
                        "status": str(fast.get("status") or "completed"),
                        "summary": msg,
                        "spoken_summary": _to_spoken(msg),
                        "actions": list(fast.get("actions") or []),
                        "fast_path": True,
                        **self.get_state(),
                    }

            # 2. Closed-loop Live UIA AI Agent (observes real accessibility tree directly, zero screenshots!)
            history: List[str] = []
            executed: List[str] = []
            last_action_sig = ""
            stuck_repeats = 0
            last_changed = True
            cached_uia: Optional[Dict[str, Any]] = None
            open_wins = await asyncio.to_thread(list_visible_windows, 10)
            for step_idx in range(1, max(1, min(14, max_steps)) + 1):
                if skydive_kill_switch.stopped:
                    self.mode = "stopped"
                    msg = skydive_kill_switch.reason or "Stopped by emergency kill switch."
                    self._push_step("stopped", msg)
                    return {"ok": False, "status": "stopped", "summary": msg, "actions": executed, **self.get_state()}

                self.mode = "observing"
                if cached_uia is not None:
                    uia = cached_uia
                    cached_uia = None
                else:
                    uia = await asyncio.to_thread(collect_uia_elements, 65, 16, 650)
                self.target_window = str(uia.get("window_title") or "Desktop")
                self.last_uia_count = int(uia.get("count") or 0)
                sig_before = _state_signature(uia)
                digest = _uia_digest(uia, open_wins)

                self.mode = "thinking"
                self._push_step("thinking", f"Step {step_idx}: reading '{self.target_window}' ({self.last_uia_count} controls)")
                action = await self._ask_planner(clean_goal, digest, history)
                if not action:
                    msg = "Skydive planner could not reach a live AI model right now."
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("error", msg)
                    return {"ok": False, "status": "failed", "summary": msg, "actions": executed, **self.get_state()}

                act_name = str(action.get("action") or "").lower().strip()
                if act_name == "done":
                    summary = str(action.get("summary") or f"Completed: {clean_goal}").strip()
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", summary)
                    return {
                        "ok": True,
                        "status": "completed",
                        "summary": summary,
                        "spoken_summary": _to_spoken(summary),
                        "actions": executed,
                        "fast_path": False,
                        **self.get_state(),
                    }

                if act_name == "fail":
                    reason = str(action.get("reason") or "Could not complete instruction on current screen.").strip()
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("error", reason)
                    return {"ok": False, "status": "failed", "summary": reason, "actions": executed, **self.get_state()}

                if act_name == "ask_confirm" and not approved:
                    reason = str(action.get("reason") or "Confirmation required before continuing.").strip()
                    is_send = any(k in reason.lower() for k in ("send", "message", "reply", "forward", "whatsapp"))
                    spoken_ac = "Should I send it directly, or leave it for you to send?" if is_send else "Say yes to proceed."
                    self.pending_confirm = {"goal": goal, "reason": reason, "risk_words": ["send"] if is_send else []}
                    self.mode = "awaiting_approval"
                    self._push_step("confirm", reason)
                    return {
                        "ok": False,
                        "status": "awaiting_approval",
                        "summary": reason,
                        "spoken_summary": spoken_ac,
                        "needs_confirm": self.pending_confirm,
                        "actions": executed,
                        **self.get_state(),
                    }

                act_sig = json.dumps(action, sort_keys=True)
                # Only stop if the exact same action repeated AND the screen didn't change
                # (legitimate loops like clicking 'Add question' multiple times are allowed!)
                if act_sig == last_action_sig and not last_changed:
                    stuck_repeats += 1
                    if stuck_repeats >= 2:
                        msg = "I got stuck on that step. Try telling me the next button to click."
                        self.mode = "listening" if self.active else "idle"
                        self._push_step("error", msg)
                        return {"ok": False, "status": "failed", "summary": msg, "spoken_summary": "Got stuck on that step.", "actions": executed, **self.get_state()}
                else:
                    last_action_sig = act_sig
                    stuck_repeats = 0

                self.mode = "acting"
                self._push_step("acting", f"Step {step_idx}: {act_name} {action.get('ref_id') or action.get('app') or action.get('title') or action.get('combo') or ''}".strip())
                try:
                    outcome, msg = await asyncio.to_thread(self._run_atomic_action, action, uia, approved, clean_goal)
                except Exception as act_exc:
                    outcome, msg = "err", f"{act_name} error: {act_exc}"
                executed.append(f"{act_name}: {msg}")

                if outcome == "confirm":
                    is_send = any(k in msg.lower() for k in ("send", "message", "reply", "forward", "whatsapp"))
                    spoken_oc = "Should I send it directly, or leave it for you to send?" if is_send else "Say yes to proceed."
                    self.pending_confirm = {"goal": goal, "reason": msg, "risk_words": ["send"] if is_send else []}
                    self.mode = "awaiting_approval"
                    self._push_step("confirm", msg)
                    return {
                        "ok": False,
                        "status": "awaiting_approval",
                        "summary": msg,
                        "spoken_summary": spoken_oc,
                        "needs_confirm": self.pending_confirm,
                        "actions": executed,
                        **self.get_state(),
                    }
                if outcome == "blocked":
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("blocked", msg)
                    return {"ok": False, "status": "blocked", "summary": msg, "actions": executed, **self.get_state()}

                # Wait slightly longer after modal/reload buttons so the dialog/page renders before re-reading UIA
                settle_s = 0.25
                if act_name == "click_ref" and outcome == "ok":
                    msg_low = msg.lower()
                    if any(k in msg_low for k in ("'use here'", "'leave'", "'reload'", "'try again'", "'got it'", "'retry'", "'refresh'")):
                        settle_s = 2.0
                    elif any(k in msg_low for k in ("'choose image'", "'edit header image'", "'customize theme'", "'help me create")):
                        settle_s = 1.0
                await asyncio.sleep(settle_s)
                uia_after = await asyncio.to_thread(collect_uia_elements, 65, 16, 650)
                cached_uia = uia_after
                if act_name in ("focus_window", "open_app", "open_url"):
                    open_wins = await asyncio.to_thread(list_visible_windows, 10)
                changed = _state_signature(uia_after) != sig_before
                last_changed = changed
                history.append(f"{act_name} -> {outcome}: {msg} (screen_changed={changed})")

                # Short-circuit single direct launch/download steps when verified successful
                if act_name in ("download_app", "open_url") and outcome == "ok":
                    self.mode = "listening" if self.active else "idle"
                    self._push_step("done", msg)
                    return {"ok": True, "status": "completed", "summary": msg, "spoken_summary": _to_spoken(msg), "actions": executed, **self.get_state()}

            final_msg = executed[-1] if executed else "Reached max live steps without completing the goal."
            self.mode = "listening" if self.active else "idle"
            self._push_step("done", f"Stopped after {max_steps} steps: {final_msg}")
            return {"ok": bool(executed), "status": "completed" if executed else "failed", "summary": final_msg, "spoken_summary": _to_spoken(final_msg), "actions": executed, **self.get_state()}


skydive_live_session = SkydiveLiveSession()
