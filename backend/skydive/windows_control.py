"""Windows UIA element inspection, SendInput OUR_TAG injection, and KillSwitch hooks adapted from Freefall (MIT)."""

from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.core.logger import app_logger

# Tag stamped into SendInput dwExtraInfo so LL hooks ignore NOVA's own synthetic input
OUR_TAG = 0x4E4F5641  # "NOVA"

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WHEEL_DELTA = 120

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MOUSEWHEEL = 0x020A
WM_QUIT = 0x0012
VK_ESCAPE = 0x1B

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t


class KillSwitch:
    """Thread-safe emergency stop: double-Esc within window_s or explicit human takeover halts GUI automation."""

    def __init__(self, window_s: float = 1.0):
        self.window_s = float(window_s)
        self._lock = threading.Lock()
        self._last_esc: Optional[float] = None
        self._stopped = threading.Event()
        self.reason: Optional[str] = None
        self.triggered_at: Optional[float] = None

    def on_escape(self, t: Optional[float] = None) -> bool:
        now = time.monotonic() if t is None else float(t)
        with self._lock:
            if self._last_esc is not None and 0.0 <= (now - self._last_esc) <= self.window_s:
                self._last_esc = None
                self.reason = "Esc pressed twice"
                self.triggered_at = now
                self._stopped.set()
                return True
            self._last_esc = now
            return False

    def on_human_takeover(self, source: str = "human input") -> None:
        self.trigger(f"Paused for {source}")

    def trigger(self, reason: str = "Manual stop") -> None:
        with self._lock:
            if not self._stopped.is_set():
                self.reason = reason
                self.triggered_at = time.monotonic()
                self._stopped.set()

    def reset(self) -> None:
        with self._lock:
            self._last_esc = None
            self.reason = None
            self.triggered_at = None
            self._stopped.clear()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()


skydive_kill_switch = KillSwitch(window_s=1.0)


@dataclass(frozen=True)
class UIAElement:
    """Accessible UI element indexed `#1, #2, ...` with strict password masking."""

    ref_id: str
    role: str
    name: str
    automation_id: str = ""
    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0
    is_password: bool = False
    patterns: Tuple[str, ...] = ()

    @property
    def center(self) -> Tuple[int, int]:
        return ((self.left + self.right) // 2, (self.top + self.bottom) // 2)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ref_id": self.ref_id,
            "role": self.role,
            "name": "[REDACTED_PASSWORD]" if self.is_password else self.name,
            "automation_id": self.automation_id,
            "rect": [self.left, self.top, self.right, self.bottom],
            "center": list(self.center),
            "is_password": self.is_password,
            "patterns": list(self.patterns),
        }


_INTERACTIVE_ROLES = frozenset(
    {
        "Button",
        "Hyperlink",
        "Edit",
        "TabItem",
        "MenuItem",
        "ListItem",
        "CheckBox",
        "RadioButton",
        "ComboBox",
        "SplitButton",
        "TreeItem",
        "Slider",
        "Document",
    }
)


_PROCESS_ALIASES: Dict[str, str] = {
    "brave": "brave.exe",
    "brave browser": "brave.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "notepad": "notepad.exe",
    "calc": "calculatorapp.exe",
    "calculator": "calculatorapp.exe",
    "vscode": "code.exe",
    "vs code": "code.exe",
    "visual studio code": "code.exe",
    "code": "code.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "terminal": "windowsterminal.exe",
    "windows terminal": "windowsterminal.exe",
    "powershell": "powershell.exe",
    "blender": "blender.exe",
    "spotify": "spotify.exe",
    "discord": "discord.exe",
    "telegram": "telegram.exe",
    "whatsapp": "whatsapp.exe",
}

_BROWSER_PROCESSES = frozenset({"brave.exe", "chrome.exe", "msedge.exe"})

_FRIENDLY_PROCESS_NAMES: Dict[str, str] = {
    "brave.exe": "Brave",
    "chrome.exe": "Chrome",
    "msedge.exe": "Edge",
    "notepad.exe": "Notepad",
    "calculatorapp.exe": "Calculator",
    "code.exe": "VS Code",
    "explorer.exe": "Explorer",
    "windowsterminal.exe": "Terminal",
    "powershell.exe": "PowerShell",
    "blender.exe": "Blender",
    "spotify.exe": "Spotify",
    "discord.exe": "Discord",
    "telegram.exe": "Telegram",
    "whatsapp.exe": "WhatsApp",
    "electron.exe": "ADA",
}


def _get_hwnd_process_name(hwnd: int) -> str:
    """Resolve lowercase executable name (e.g. 'brave.exe') for a Win32 hwnd with zero extra deps."""
    if not hwnd or os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            buf_len = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                return os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def _friendly_app_label(proc_name: str) -> str:
    p = (proc_name or "").lower().strip()
    if not p:
        return ""
    if p in _FRIENDLY_PROCESS_NAMES:
        return _FRIENDLY_PROCESS_NAMES[p]
    return os.path.splitext(p)[0].replace("_", " ").title()


def _match_window_record(wins: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    """Find best matching window by process alias (handles Brave dropping '- Brave'!), app label, then title."""
    q = re.sub(r"\s+", " ", (query or "").strip().lower())
    if not q:
        return None
    # Strip trailing generic nouns so "brave window" / "brave browser" / "brave tab" all resolve to brave
    q_core = re.sub(r"\s+(?:window|tab|app|browser)$", "", q).strip() or q
    is_ada_query = any(k in q_core for k in ("ada", "nova", "electron"))

    if q_core == "browser":
        hit = next((w for w in wins if (w.get("process") or "").lower() in _BROWSER_PROCESSES), None)
        if hit:
            return hit

    alias_exe = _PROCESS_ALIASES.get(q) or _PROCESS_ALIASES.get(q_core)
    if alias_exe:
        hit = next((w for w in wins if (w.get("process") or "").lower() == alias_exe), None)
        if hit:
            return hit

    # Match friendly app label or raw process name (e.g. "brave" -> Brave)
    hit = next(
        (
            w
            for w in wins
            if (is_ada_query or (w.get("process") or "").lower() != "electron.exe")
            and (
                q_core == (w.get("app") or "").lower()
                or q_core == os.path.splitext((w.get("process") or "").lower())[0]
            )
        ),
        None,
    )
    if hit:
        return hit

    # Title substring match (avoid letting ADA's own overlay steal focus for non-ADA queries)
    hit = next(
        (
            w
            for w in wins
            if (is_ada_query or (w.get("process") or "").lower() != "electron.exe")
            and (q in (w.get("title") or "").lower() or q_core in (w.get("title") or "").lower())
        ),
        None,
    )
    if hit:
        return hit

    # Last resort: match explicit process alias token inside noisy STT (e.g. "brave dare" -> Brave)
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", q_core) if len(tok) >= 4]
    for tok in tokens:
        tok_exe = _PROCESS_ALIASES.get(tok)
        if tok_exe:
            hit = next((w for w in wins if (w.get("process") or "").lower() == tok_exe), None)
            if hit:
                return hit

    return next((w for w in wins if q in (w.get("title") or "").lower()), None)


def is_foreground_process(expected_query: str) -> bool:
    """Verify the actual OS foreground window matches `expected_query` (Freefall TARGET_NOT_IN_FRONT guard)."""
    q = (expected_query or "").strip().lower()
    if not q or os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        if not fg_hwnd:
            return False
        proc = _get_hwnd_process_name(fg_hwnd)
        app = _friendly_app_label(proc).lower()
        q_core = re.sub(r"\s+(?:window|tab|app|browser)$", "", q).strip() or q
        if q_core == "browser":
            return proc in _BROWSER_PROCESSES
        alias_exe = _PROCESS_ALIASES.get(q) or _PROCESS_ALIASES.get(q_core)
        if alias_exe:
            return proc == alias_exe
        if q_core == app or q_core == os.path.splitext(proc)[0]:
            return True
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(fg_hwnd, buf, 512)
        return q_core in (buf.value or "").lower()
    except Exception:
        return False


def list_visible_windows(limit: int = 12) -> List[Dict[str, Any]]:
    """List visible top-level application windows with hwnd, process name, friendly app label, and title."""
    try:
        import uiautomation as auto
    except Exception:
        return []
    wins: List[Dict[str, Any]] = []
    try:
        with auto.UIAutomationInitializerInThread():
            for w in (auto.GetRootControl().GetChildren() or [])[:40]:
                try:
                    title = str(getattr(w, "Name", "") or "").strip()
                    if not title or title == "Program Manager":
                        continue
                    rect = getattr(w, "BoundingRectangle", None)
                    if not rect or (rect.right - rect.left) < 120 or (rect.bottom - rect.top) < 80:
                        continue
                    hwnd = int(getattr(w, "NativeWindowHandle", 0) or 0)
                    proc = _get_hwnd_process_name(hwnd)
                    wins.append(
                        {
                            "title": title[:80],
                            "hwnd": hwnd,
                            "class_name": str(getattr(w, "ClassName", "") or ""),
                            "process": proc,
                            "app": _friendly_app_label(proc),
                        }
                    )
                    if len(wins) >= limit:
                        break
                except Exception:
                    continue
    except Exception:
        pass
    return wins


def focus_window_by_title(query: str) -> Tuple[bool, str]:
    """Bring a visible top-level window matching `query` (by process alias or title) to the foreground."""
    q = (query or "").strip().lower()
    if not q or os.name != "nt":
        return False, "No window query provided."
    wins = list_visible_windows(limit=25)
    hit = _match_window_record(wins, q)
    if not hit or not hit.get("hwnd"):
        return False, f"No open window matched '{query}'."
    app_tag = f" [{hit['app']}]" if hit.get("app") else ""
    try:
        hwnd = int(hit["hwnd"])
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        # Attach input threads cleanly (never synthesize Alt — avoids triggering Task Switching!)
        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        time.sleep(0.28)
        now_fg = int(user32.GetForegroundWindow() or 0)
        if now_fg == hwnd:
            return True, f"Focused window '{hit['title']}'{app_tag}."
        return True, f"Brought window '{hit['title']}'{app_tag} forward."
    except Exception as exc:
        return False, f"Could not focus '{hit['title']}'{app_tag}: {exc}"


def _pick_uia_top_window(top_controls: List[Any], window_query: str) -> Any:
    """Resolve a UIA top-level control matching window_query by process alias, app label, or title."""
    tq = (window_query or "").strip().lower()
    if not tq or not top_controls:
        return None
    recs: List[Dict[str, Any]] = []
    by_idx: List[Any] = []
    for w in top_controls[:40]:
        try:
            wn = str(getattr(w, "Name", "") or "").strip()
            if not wn:
                continue
            hwnd = int(getattr(w, "NativeWindowHandle", 0) or 0)
            proc = _get_hwnd_process_name(hwnd)
            recs.append({"title": wn, "hwnd": hwnd, "process": proc, "app": _friendly_app_label(proc), "_idx": len(by_idx)})
            by_idx.append(w)
        except Exception:
            continue
    hit = _match_window_record(recs, tq)
    return by_idx[hit["_idx"]] if hit is not None else None


def find_control_by_name(
    window_query: str,
    target_names: Tuple[str, ...],
    roles: Tuple[str, ...] = ("Button", "Hyperlink", "MenuItem", "TabItem"),
    max_nodes: int = 2500,
    max_depth: int = 26,
    exact: bool = True,
) -> Optional[Dict[str, Any]]:
    """Deeply locate a specific visible control inside a matching window without child-slice truncation."""
    try:
        import uiautomation as auto
    except Exception:
        return None
    wanted = {n.strip().lower() for n in target_names if n.strip()}
    wanted_roles = {r.strip().lower() for r in roles if r.strip()}
    if not wanted:
        return None
    try:
        with auto.UIAutomationInitializerInThread():
            top = auto.GetRootControl().GetChildren() or []
            root = _pick_uia_top_window(top, window_query)
            if root is None:
                root = auto.GetForegroundControl()
            if root is None:
                return None
            q: List[Tuple[Any, int]] = [(root, 0)]
            seen = 0
            sw = int(ctypes.windll.user32.GetSystemMetrics(78)) or 3840
            sh = int(ctypes.windll.user32.GetSystemMetrics(79)) or 2160
            sx = int(ctypes.windll.user32.GetSystemMetrics(76))
            sy = int(ctypes.windll.user32.GetSystemMetrics(77))
            matches: List[Dict[str, Any]] = []
            while q and seen < max_nodes:
                c, d = q.pop(0)
                seen += 1
                try:
                    ct = str(getattr(c, "ControlTypeName", "") or "").replace("Control", "")
                    nm = str(getattr(c, "Name", "") or "").strip()
                    r = getattr(c, "BoundingRectangle", None)
                    if r and nm and ct.lower() in wanted_roles:
                        w = int(r.right - r.left)
                        h = int(r.bottom - r.top)
                        cx = (int(r.left) + int(r.right)) // 2
                        cy = (int(r.top) + int(r.bottom)) // 2
                        on_screen = w > 4 and h > 4 and sx <= cx <= sx + sw and sy <= cy <= sy + sh
                        low_nm = nm.lower()
                        hit = (low_nm in wanted) if exact else any(wn in low_nm for wn in wanted)
                        if on_screen and hit:
                            matches.append(
                                {
                                    "role": ct,
                                    "name": nm,
                                    "rect": [int(r.left), int(r.top), int(r.right), int(r.bottom)],
                                    "center": [cx, cy],
                                }
                            )
                    if d < max_depth:
                        for ch in (c.GetChildren() or []):
                            q.append((ch, d + 1))
                except Exception:
                    continue
            # Prefer bottom-most match (so modal confirm button wins over top toolbar button on 2-step dialogs!)
            if matches:
                return sorted(matches, key=lambda m: (m["center"][1], m["center"][0]), reverse=True)[0]
    except Exception:
        pass
    return None


def switch_browser_tab(query: str, browser_query: str = "Brave") -> Tuple[bool, str]:
    """Fast (~300ms) zero-LLM switch to an open browser tab matching `query` via UIA TabItemControl."""
    q_raw = (query or "").strip().lower()
    if not q_raw or os.name != "nt":
        return False, "No tab query provided."
    try:
        import uiautomation as auto
    except Exception as exc:
        return False, f"uiautomation unavailable: {exc}"

    ok_f, _ = focus_window_by_title(browser_query)
    if not ok_f:
        for alt in ("Brave", "Chrome", "Edge"):
            if alt.lower() != browser_query.lower():
                ok_f, _ = focus_window_by_title(alt)
                if ok_f:
                    browser_query = alt
                    break
    if not ok_f:
        return False, "No open browser window found."

    stop_words = {
        "switch", "to", "the", "my", "tab", "window", "browser", "page", "open", "opened",
        "go", "show", "on", "in", "a", "an", "now", "please", "can", "you", "could",
        "which", "is", "that", "are", "currently", "existing", "already", "brave", "chrome", "edge",
    }
    q_tokens = [tok for tok in re.split(r"[^a-z0-9]+", q_raw) if len(tok) >= 2 and tok not in stop_words]
    if not q_tokens:
        return False, f"No tab keywords in '{query}'."

    best: Optional[Tuple[int, str, int, int]] = None
    try:
        with auto.UIAutomationInitializerInThread():
            root = _pick_uia_top_window(auto.GetRootControl().GetChildren() or [], browser_query)
            if not root:
                return False, f"Could not inspect {browser_query} tabs."
            queue: List[Tuple[Any, int]] = [(root, 0)]
            seen = 0
            while queue and seen < 520:
                ctrl, d = queue.pop(0)
                seen += 1
                try:
                    ct = str(getattr(ctrl, "ControlTypeName", "") or "")
                    if ct == "TabItemControl":
                        nm = str(getattr(ctrl, "Name", "") or "").strip()
                        nm_low = nm.lower()
                        score = sum(2 if re.search(rf"\b{re.escape(tok)}\b", nm_low) else (1 if tok in nm_low else 0) for tok in q_tokens)
                        rect = getattr(ctrl, "BoundingRectangle", None)
                        if score > 0 and rect and (rect.right - rect.left) > 10 and (rect.bottom - rect.top) > 10:
                            cx = (int(rect.left) + int(rect.right)) // 2
                            cy = (int(rect.top) + int(rect.bottom)) // 2
                            if best is None or score > best[0]:
                                best = (score, nm, cx, cy)
                    elif d < 11 and ct != "DocumentControl":
                        for ch in (ctrl.GetChildren() or [])[:40]:
                            queue.append((ch, d + 1))
                except Exception:
                    continue
    except Exception as exc:
        return False, f"Tab lookup failed: {exc}"

    if not best:
        return False, f"No open {browser_query} tab matched '{query}'."
    _, tab_name, cx, cy = best
    short_name = re.sub(
        r"\s*-\s*(?:Audio playing|Muted|Camera and microphone recording|Sharing this tab|Memory usage).*$",
        "",
        tab_name,
        flags=re.I,
    ).strip()[:50]
    # Click the tab directly via our tagged SendInput driver
    driver = WindowsInputDriver()
    driver.click_xy(cx, cy)
    time.sleep(0.22)
    return True, f"Switched to '{short_name}' tab."


def collect_uia_elements(
    max_elements: int = 65,
    max_depth: int = 16,
    max_nodes: int = 850,
    target_window_query: str = "",
) -> Dict[str, Any]:
    """Walk Windows UIA tree deeply (works on Brave/Chrome/Electron/WinUI), masking password fields."""
    try:
        import uiautomation as auto
    except Exception as exc:
        return {"ok": False, "error": f"uiautomation unavailable: {exc}", "window_title": "", "elements": []}

    elements: List[UIAElement] = []
    window_title = ""
    class_name = ""
    try:
        with auto.UIAutomationInitializerInThread():
            root = None
            if target_window_query:
                root = _pick_uia_top_window(auto.GetRootControl().GetChildren() or [], target_window_query)
            if root is None:
                root = auto.GetForegroundControl()
            if not root:
                return {"ok": False, "error": "No active foreground window", "window_title": "", "elements": []}
            window_title = str(getattr(root, "Name", "") or "")
            class_name = str(getattr(root, "ClassName", "") or "")
            hwnd = int(getattr(root, "NativeWindowHandle", 0) or 0)
            proc_name = _get_hwnd_process_name(hwnd)

            # Wake Chromium accessibility cleanly with short timeout (never stall 250ms per step)
            try:
                if hwnd and "chrome_widgetwin" in class_name.lower():
                    ctypes.windll.user32.SendMessageTimeoutW(hwnd, 0x003D, 0, -4, 0x0002, 60, None)
            except Exception:
                pass

            # On Chromium browsers (Brave/Chrome/Edge), prioritize the active webpage DocumentControl
            # so bookmarks/toolbar chrome never starve out actual webpage buttons, inputs, and links!
            doc_root = None
            is_browser = (proc_name in _BROWSER_PROCESSES) or any(b in window_title.lower() for b in ("brave", "chrome", "edge"))
            if is_browser:
                dq: List[Tuple[Any, int]] = [(root, 0)]
                dseen = 0
                while dq and dseen < 600:
                    c, dp = dq.pop(0)
                    dseen += 1
                    try:
                        ct = str(getattr(c, "ControlTypeName", "") or "")
                        nm = str(getattr(c, "Name", "") or "").strip()
                        if ct == "DocumentControl" and nm and "brave" not in nm.lower() and nm not in ("New Tab",):
                            doc_root = c
                            break
                        if dp < 14:
                            for ch in (c.GetChildren() or [])[:50]:
                                dq.append((ch, dp + 1))
                    except Exception:
                        continue

            # If a nested in-page modal/iframe dialog exists (e.g. Google Forms 'Select Header' / 'OnePick' / Drive picker),
            # promote it ahead of the dimmed background document so its tiles, buttons, and 'Insert' get refs #1..#50!
            modal_root = None
            modal_rect = None
            if doc_root is not None:
                dr = getattr(doc_root, "BoundingRectangle", None)
                doc_w = int(dr.right - dr.left) if dr else 1920
                doc_h = int(dr.bottom - dr.top) if dr else 1080
                mq: List[Tuple[Any, int]] = [(doc_root, 0)]
                mseen = 0
                best_depth = -1
                while mq and mseen < 450:
                    mc, md = mq.pop(0)
                    mseen += 1
                    try:
                        mct = str(getattr(mc, "ControlTypeName", "") or "")
                        mnm = str(getattr(mc, "Name", "") or "").strip()
                        mr = getattr(mc, "BoundingRectangle", None)
                        if md > 0 and mr and mct in ("WindowControl", "DialogControl", "DocumentControl"):
                            mw = int(mr.right - mr.left)
                            mh = int(mr.bottom - mr.top)
                            smaller_than_page = (mw < doc_w * 0.94 or mh < doc_h * 0.94)
                            if mw >= 240 and mh >= 180 and smaller_than_page and (mnm or mct in ("DialogControl", "WindowControl")):
                                if md >= best_depth:
                                    best_depth = md
                                    modal_root = mc
                                    modal_rect = (int(mr.left), int(mr.top), int(mr.right), int(mr.bottom))
                        if md < 12:
                            for mch in (mc.GetChildren() or [])[:35]:
                                mq.append((mch, md + 1))
                    except Exception:
                        continue

            if modal_root is not None:
                walk_roots = [modal_root, doc_root]
            else:
                walk_roots = [doc_root, root] if doc_root is not None else [root]
            text_count = 0
            seen_keys = set()
            seen = 0
            # Keep screen bounds filter so hidden offscreen accessibility nodes (e.g. x=9831) are skipped
            sw = int(ctypes.windll.user32.GetSystemMetrics(78)) or 3840  # SM_CXVIRTUALSCREEN
            sh = int(ctypes.windll.user32.GetSystemMetrics(79)) or 2160  # SM_CYVIRTUALSCREEN
            sx = int(ctypes.windll.user32.GetSystemMetrics(76))
            sy = int(ctypes.windll.user32.GetSystemMetrics(77))

            for wr_idx, wr in enumerate(walk_roots):
                if wr is None or len(elements) >= max_elements:
                    continue
                is_modal_walk = (modal_root is not None and wr_idx == 0)
                is_bg_doc = (modal_root is not None and wr_idx == 1)
                # Reserve almost all budget for the active modal or webpage Document
                cap = max_elements if (wr_idx == 1 or (doc_root is None and modal_root is None)) else max(15, max_elements - 10)
                queue: List[Tuple[Any, int]] = [(wr, 0)]
                w_seen = 0
                w_max_nodes = max_nodes if wr_idx == 0 else 350
                w_max_depth = max(max_depth, 22) if (doc_root is not None and wr_idx == 0) else max_depth
                while queue and len(elements) < cap and w_seen < w_max_nodes:
                    ctrl, depth = queue.pop(0)
                    w_seen += 1
                    seen += 1
                    try:
                        is_pw = bool(getattr(ctrl, "IsPassword", False))
                        ctrl_type = str(getattr(ctrl, "ControlTypeName", "") or "").replace("Control", "")
                        raw_name = str(getattr(ctrl, "Name", "") or "").strip()
                        auto_id = str(getattr(ctrl, "AutomationId", "") or "").strip()
                        rect = getattr(ctrl, "BoundingRectangle", None)
                        w = int(rect.right - rect.left) if rect else 0
                        h = int(rect.bottom - rect.top) if rect else 0
                        cx = (int(rect.left) + int(rect.right)) // 2 if rect else -1
                        cy = (int(rect.top) + int(rect.bottom)) // 2 if rect else -1

                        if "password" in (raw_name + " " + auto_id).lower():
                            is_pw = True

                        on_screen = (sx <= cx <= sx + sw) and (sy <= cy <= sy + sh)
                        # Clip scrolled-out items inside modal iframes so visible tiles/buttons aren't starved
                        if is_modal_walk and modal_rect is not None:
                            ml, mt, mr_x, mb_y = modal_rect
                            on_screen = on_screen and (ml <= cx <= mr_x) and (mt <= cy <= mb_y)
                        is_interactive = ctrl_type in _INTERACTIVE_ROLES
                        is_useful_text = ctrl_type == "Text" and bool(raw_name) and text_count < 14
                        # On outer browser shell when webpage doc was found, keep only Address bar / TabItems
                        if modal_root is None and doc_root is not None and wr_idx == 1 and ctrl_type not in ("Edit", "TabItem"):
                            is_useful_text = False
                            is_interactive = False
                        if is_bg_doc and ctrl_type not in ("Button", "Edit"):
                            is_useful_text = False
                            is_interactive = False

                        if (
                            depth > 0
                            and w > 6
                            and h > 6
                            and on_screen
                            and (is_interactive or is_useful_text or is_pw)
                            and (raw_name or auto_id or is_pw)
                        ):
                            dedup_key = (ctrl_type, raw_name[:40], int(rect.left) // 8, int(rect.top) // 8)
                            if dedup_key not in seen_keys:
                                seen_keys.add(dedup_key)
                                if is_useful_text:
                                    text_count += 1
                                patterns = []
                                for pat_attr, pat_label in (
                                    ("GetInvokePattern", "Invoke"),
                                    ("GetValuePattern", "Value"),
                                    ("GetTogglePattern", "Toggle"),
                                    ("GetSelectionItemPattern", "SelectionItem"),
                                ):
                                    try:
                                        if callable(getattr(ctrl, pat_attr, None)):
                                            patterns.append(pat_label)
                                    except Exception:
                                        pass
                                ref_num = len(elements) + 1
                                elements.append(
                                    UIAElement(
                                        ref_id=f"#{ref_num}",
                                        role=ctrl_type or "Element",
                                        name="[REDACTED_PASSWORD]" if is_pw else raw_name[:90],
                                        automation_id=auto_id[:60],
                                        left=int(rect.left),
                                        top=int(rect.top),
                                        right=int(rect.right),
                                        bottom=int(rect.bottom),
                                        is_password=is_pw,
                                        patterns=tuple(patterns),
                                    )
                                )

                        if depth < w_max_depth:
                            for child in (ctrl.GetChildren() or [])[:55]:
                                queue.append((child, depth + 1))
                    except Exception:
                        continue
    except Exception as exc:
        app_logger.debug(f"[Skydive UIA] Inspection warning: {exc}")
        return {"ok": False, "error": str(exc), "window_title": window_title, "elements": []}

    return {
        "ok": True,
        "window_title": window_title,
        "class_name": class_name,
        "count": len(elements),
        "nodes_scanned": seen,
        "elements": [el.to_dict() for el in elements],
    }


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


_HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class InputInterruptWatcher:
    """Listens to Windows LL hooks during active GUI driving so Escx2 or user input stops immediately."""

    def __init__(self, kill_switch: Optional[KillSwitch] = None, stop_on_user_input: bool = True):
        self.kill_switch = kill_switch or skydive_kill_switch
        self.stop_on_user_input = stop_on_user_input
        self._thread: Optional[threading.Thread] = None
        self._tid: Optional[int] = None
        self._stop_event = threading.Event()
        self._kbd_proc = None
        self._mouse_proc = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="skydive-input-hook", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._tid:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None
        self._tid = None

    def _loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._tid = kernel32.GetCurrentThreadId()

        def kbd_handler(nCode, wParam, lParam):
            if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                info = _KBDLLHOOKSTRUCT.from_address(lParam)
                if int(info.dwExtraInfo) != OUR_TAG:
                    if int(info.vkCode) == VK_ESCAPE:
                        self.kill_switch.on_escape()
                    elif self.stop_on_user_input:
                        self.kill_switch.on_human_takeover("user keyboard input")
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        def mouse_handler(nCode, wParam, lParam):
            if nCode >= 0 and wParam in (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MOUSEWHEEL):
                info = _MSLLHOOKSTRUCT.from_address(lParam)
                if int(info.dwExtraInfo) != OUR_TAG and self.stop_on_user_input:
                    self.kill_switch.on_human_takeover("user mouse click")
            return user32.CallNextHookEx(None, nCode, wParam, lParam)

        self._kbd_proc = _HOOKPROC(kbd_handler)
        self._mouse_proc = _HOOKPROC(mouse_handler)
        h_kbd = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kbd_proc, None, 0)
        h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, None, 0)
        msg = wintypes.MSG()
        try:
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if h_kbd:
                user32.UnhookWindowsHookEx(h_kbd)
            if h_mouse:
                user32.UnhookWindowsHookEx(h_mouse)


_VK_MAP: Dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "cmd": 0x5B,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "del": 0x2E,
    "delete": 0x2E,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "home": 0x24,
    "end": 0x23,
    "pgup": 0x21,
    "pgdn": 0x22,
    "=": 0xBB,
    "+": 0xBB,
    "-": 0xBD,
}
for _i in range(1, 13):
    _VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz0123456789":
    _VK_MAP[_ch] = ord(_ch.upper())


class WindowsInputDriver:
    """Executes tagged OUR_TAG SendInput mouse/keyboard actions cleanly with kill-switch guards."""

    def __init__(self, kill_switch: Optional[KillSwitch] = None):
        self.kill_switch = kill_switch or skydive_kill_switch

    def _check_not_stopped(self) -> None:
        if self.kill_switch.stopped:
            raise InterruptedError(self.kill_switch.reason or "Skydive execution halted by KillSwitch.")

    @staticmethod
    def _send_inputs(inputs: List[_INPUT]) -> None:
        if not inputs:
            return
        arr = (_INPUT * len(inputs))(*inputs)
        ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))

    @staticmethod
    def _normalize_abs(x: int, y: int) -> Tuple[int, int]:
        u32 = ctypes.windll.user32
        left = u32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        top = u32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        width = max(1, u32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        height = max(1, u32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        nx = int(round(((x - left) / max(1, width - 1)) * 65535))
        ny = int(round(((y - top) / max(1, height - 1)) * 65535))
        return max(0, min(65535, nx)), max(0, min(65535, ny))

    def click_xy(self, x: int, y: int, button: str = "left") -> str:
        self._check_not_stopped()
        nx, ny = self._normalize_abs(x, y)
        down_flag = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
        up_flag = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
        self._send_inputs(
            [
                _INPUT(type=INPUT_MOUSE, mi=_MOUSEINPUT(nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, OUR_TAG)),
                _INPUT(type=INPUT_MOUSE, mi=_MOUSEINPUT(nx, ny, 0, down_flag | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, OUR_TAG)),
                _INPUT(type=INPUT_MOUSE, mi=_MOUSEINPUT(nx, ny, 0, up_flag | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, OUR_TAG)),
            ]
        )
        return f"Clicked {button} at ({x}, {y})"

    def scroll(self, direction: str = "down", notches: int = 3) -> str:
        self._check_not_stopped()
        delta = (-WHEEL_DELTA * max(1, notches)) if direction == "down" else (WHEEL_DELTA * max(1, notches))
        self._send_inputs(
            [_INPUT(type=INPUT_MOUSE, mi=_MOUSEINPUT(0, 0, delta & 0xFFFFFFFF, MOUSEEVENTF_WHEEL, 0, OUR_TAG))]
        )
        return f"Scrolled {direction} {notches} notch(es)"

    def press_combo(self, combo: str) -> str:
        self._check_not_stopped()
        parts = [p.strip().lower() for p in (combo or "").split("+") if p.strip()]
        vks = [_VK_MAP[p] for p in parts if p in _VK_MAP]
        if not vks:
            raise ValueError(f"Unsupported key combo '{combo}'")
        downs = [_INPUT(type=INPUT_KEYBOARD, ki=_KEYBDINPUT(vk, 0, 0, 0, OUR_TAG)) for vk in vks]
        ups = [_INPUT(type=INPUT_KEYBOARD, ki=_KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, OUR_TAG)) for vk in reversed(vks)]
        self._send_inputs(downs + ups)
        return f"Pressed {combo}"

    def type_text(self, text: str) -> str:
        self._check_not_stopped()
        inputs: List[_INPUT] = []
        for ch in text:
            code = ord(ch)
            inputs.append(_INPUT(type=INPUT_KEYBOARD, ki=_KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, OUR_TAG)))
            inputs.append(_INPUT(type=INPUT_KEYBOARD, ki=_KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, OUR_TAG)))
        self._send_inputs(inputs)
        return f"Typed {len(text)} character(s)"
