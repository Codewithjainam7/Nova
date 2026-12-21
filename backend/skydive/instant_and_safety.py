"""Freefall-inspired <1ms instant command grammar and offline 0ms GUI safety gate."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class InstantAction:
    """Zero-LLM action emitted deterministically in <1ms."""

    raw_text: str
    verb: str
    command_line: str
    args: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SafetyDecision:
    """Offline safety verdict for any GUI or Skydive command."""

    verdict: str  # allow | confirm | deny
    reason: str
    matched_risk_words: Tuple[str, ...] = ()
    dry_run: bool = False


_POLITE_PREFIX = re.compile(
    r"^(?:please\s+|hey\s+(?:ada|dimitrescu|dimistreu)[,\s]+|(?:ada|dimitrescu|dimistreu)[,\s]+|can\s+you\s+|could\s+you\s+)+",
    re.I,
)
_PLEASE_SUFFIX = re.compile(r"\s+please[.!]*$", re.I)
_TASKY_CONNECTORS = re.compile(
    r"\b(?:and|then|into|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]",
    re.I,
)
_NUMBER_RE = re.compile(r"^-?\d+$")

# High-risk irreversible action stems adapted from Freefall's decide/local.py
RISKY_ACTION_RE = re.compile(
    r"\b("
    r"send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
    r"publish(?:es|ing)?|post(?:s|ing)?|delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|"
    r"eras(?:e|es|ing|ure)|trash(?:es|ing)?|uninstall(?:s|ing)?|install(?:s|ing)?|format|"
    r"rm\s+-rf|drop\s+table|buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|payments?|checkout|"
    r"order\s+now|transfer(?:s|ring)?|passwords?|passcodes?|passphrases?|credentials?|"
    r"(?:api|secret|private)\s+keys?|sign[\s-]*in|log[\s-]*in|logins?|shutdown|restart|reboot"
    r")\b",
    re.I,
)

HARD_DENY_RE = re.compile(
    r"(?:rm\s+-rf\s+/|format\s+[a-z]:|diskpart\b|bcdedit\b|reg\s+delete\b|-encodedcommand\b|\s-enc\s)",
    re.I,
)

CLOSE_COMBO_SET = frozenset(
    {
        "alt+f4",
        "ctrl+w",
        "ctrl+q",
        "ctrl+shift+w",
        "shift+del",
        "shift+delete",
    }
)


def match_instant_command(raw_text: str) -> Optional[InstantAction]:
    """Match unambiguous single-step desktop navigation commands without LLM latency."""
    text = " ".join((raw_text or "").strip().split())
    if not text:
        return None
    text = _POLITE_PREFIX.sub("", text).strip()
    text = _PLEASE_SUFFIX.sub("", text).rstrip(" .!").strip()
    low = text.lower()

    # Exact navigation / browser shortcuts first
    exact_map = {
        "next tab": ("press", "press ctrl+tab", {"combo": "ctrl+tab"}),
        "previous tab": ("press", "press ctrl+shift+tab", {"combo": "ctrl+shift+tab"}),
        "prev tab": ("press", "press ctrl+shift+tab", {"combo": "ctrl+shift+tab"}),
        "new tab": ("press", "press ctrl+t", {"combo": "ctrl+t"}),
        "reload": ("press", "press ctrl+r", {"combo": "ctrl+r"}),
        "refresh": ("press", "press ctrl+r", {"combo": "ctrl+r"}),
        "go back": ("press", "press alt+left", {"combo": "alt+left"}),
        "back": ("press", "press alt+left", {"combo": "alt+left"}),
        "go forward": ("press", "press alt+right", {"combo": "alt+right"}),
        "zoom in": ("press", "press ctrl+=", {"combo": "ctrl+="}),
        "zoom out": ("press", "press ctrl+-", {"combo": "ctrl+-"}),
        "undo": ("press", "press ctrl+z", {"combo": "ctrl+z"}),
        "find": ("press", "press ctrl+f", {"combo": "ctrl+f"}),
        "open the find bar": ("press", "press ctrl+f", {"combo": "ctrl+f"}),
        "page down": ("scroll", "scroll down 7", {"direction": "down", "notches": 7}),
        "scroll down a page": ("scroll", "scroll down 7", {"direction": "down", "notches": 7}),
        "page up": ("scroll", "scroll up 7", {"direction": "up", "notches": 7}),
        "scroll up a page": ("scroll", "scroll up 7", {"direction": "up", "notches": 7}),
    }
    if low in exact_map:
        verb, line, args = exact_map[low]
        return InstantAction(raw_text=raw_text, verb=verb, command_line=line, args=args)

    m_scroll = re.match(r"^scroll\s+(up|down)(?:\s+(\d+))?$", low)
    if m_scroll:
        direction = m_scroll.group(1)
        notches = min(30, max(1, int(m_scroll.group(2) or 3)))
        return InstantAction(
            raw_text=raw_text,
            verb="scroll",
            command_line=f"scroll {direction} {notches}",
            args={"direction": direction, "notches": notches},
        )

    m_press = re.match(r"^press\s+([a-z0-9+_-]+)$", low)
    if m_press:
        combo = m_press.group(1)
        return InstantAction(
            raw_text=raw_text,
            verb="press",
            command_line=f"press {combo}",
            args={"combo": combo},
        )

    # Multi-clause phrases (e.g. "open blender and make a 3d car") must route to planner, never instant!
    if _TASKY_CONNECTORS.search(low):
        return None

    m_open = re.match(r"^(?:open|launch|start)\s+(?:the\s+)?([a-z0-9 ._-]{2,40})$", low)
    if m_open:
        target = m_open.group(1).strip()
        if target and len(target.split()) <= 3:
            return InstantAction(
                raw_text=raw_text,
                verb="open",
                command_line=f'open "{target}"',
                args={"app": target},
            )

    return None


def evaluate_gui_command(
    command_text: str,
    *,
    target_element_name: str = "",
    target_is_password: bool = False,
    dry_run: bool = False,
) -> SafetyDecision:
    """Two-tier deterministic safety check for GUI actions before OS injection."""
    cmd = (command_text or "").strip()
    target_low = (target_element_name or "").strip().lower()

    if target_is_password:
        return SafetyDecision(
            verdict="deny",
            reason="Blocked: password fields are masked and cannot be read or driven automatically.",
            matched_risk_words=("password_field",),
            dry_run=dry_run,
        )

    if HARD_DENY_RE.search(cmd):
        return SafetyDecision(
            verdict="deny",
            reason="Blocked by hard-deny rule: destructive shell/system pattern detected.",
            matched_risk_words=("hard_deny_shell",),
            dry_run=dry_run,
        )

    combo_m = re.search(r"\b((?:ctrl|alt|shift|win)(?:\+[a-z0-9_]+)+)\b", cmd.lower())
    if combo_m and combo_m.group(1) in CLOSE_COMBO_SET:
        return SafetyDecision(
            verdict="confirm",
            reason=f"Confirmation required before executing close/delete shortcut '{combo_m.group(1)}'.",
            matched_risk_words=(combo_m.group(1),),
            dry_run=dry_run,
        )

    # Check both command text and element floor label for high-risk irreversible words
    risk_hits: List[str] = []
    for text_part in (cmd, target_low):
        for match in RISKY_ACTION_RE.finditer(text_part):
            word = match.group(0).lower()
            if word not in risk_hits:
                risk_hits.append(word)

    # Safe cancellation buttons ("Cancel", "Dismiss") never escalate when explicitly backing out
    if target_low in {"cancel", "back", "dismiss", "close preview"}:
        risk_hits = [w for w in risk_hits if w not in ("cancel",)]

    if risk_hits:
        return SafetyDecision(
            verdict="confirm",
            reason=f"Confirmation required for sensitive target/action ({', '.join(risk_hits[:3])}).",
            matched_risk_words=tuple(risk_hits),
            dry_run=dry_run,
        )

    return SafetyDecision(
        verdict="allow",
        reason="Safe routine GUI command.",
        matched_risk_words=(),
        dry_run=dry_run,
    )
