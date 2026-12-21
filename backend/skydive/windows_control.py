"""Windows UIA element inspection, SendInput OUR_TAG injection, and KillSwitch hooks adapted from Freefall (MIT)."""

from __future__ import annotations

import ctypes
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


def collect_uia_elements(max_elements: int = 40, max_depth: int = 5) -> Dict[str, Any]:
    """Walk the foreground Windows UIA tree, masking password fields (never reads password values)."""
    try:
        import uiautomation as auto
    except Exception as exc:
        return {"ok": False, "error": f"uiautomation unavailable: {exc}", "window_title": "", "elements": []}

    elements: List[UIAElement] = []
    window_title = ""
    class_name = ""
    try:
        with auto.UIAutomationInitializerInThread():
            root = auto.GetForegroundControl()
            if not root:
                return {"ok": False, "error": "No active foreground window", "window_title": "", "elements": []}
            window_title = str(getattr(root, "Name", "") or "")
            class_name = str(getattr(root, "ClassName", "") or "")

            queue: List[Tuple[Any, int]] = [(root, 0)]
            seen = 0
            while queue and len(elements) < max_elements and seen < 250:
                ctrl, depth = queue.pop(0)
                seen += 1
                try:
                    is_pw = bool(getattr(ctrl, "IsPassword", False))
                    ctrl_type = str(getattr(ctrl, "ControlTypeName", "") or "").replace("Control", "")
                    raw_name = str(getattr(ctrl, "Name", "") or "").strip()
                    auto_id = str(getattr(ctrl, "AutomationId", "") or "").strip()
                    rect = getattr(ctrl, "BoundingRectangle", None)
                    w = int(rect.right - rect.left) if rect else 0
                    h = int(rect.bottom - rect.top) if rect else 0

                    if "password" in (raw_name + " " + auto_id).lower():
                        is_pw = True

                    if depth > 0 and w > 4 and h > 4 and (raw_name or auto_id or is_pw):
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

                    if depth < max_depth:
                        for child in (ctrl.GetChildren() or [])[:35]:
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
