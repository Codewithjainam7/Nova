"""
ADA Mark VII - Autonomous Wake Word & Real-time Voice Listener Engine
Listens continuously for "Hey ADA" or "ADA" across the operating system.
When triggered with "Hey ADA", verbally responds with "Yes, Boss?" or "Yeah, Boss?"
in ADA's signature Sonia HD studio neural voice, then actively listens for and
executes the user's spoken directive with ultra-fast Groq Whisper transcription.
"""

import os
import re
import time
import io
import math
import struct
import wave
import random
import threading
import winsound
from typing import Optional, Callable
import speech_recognition as sr
from backend.core.logger import app_logger

# Multi-agent wake word regex: matches explicit "Hey/Hi/Hello/OK/Oye <AGENT>" for ALL squad agents
# (ADA, LEON, WESKER, DIMITRESCU, JARVIS, ARYA), with optional punctuation and phonetic/Hindi variants.
_WAKE_GREET = r"(?:hey|hi|hello|ok|okay|oye|hei|हे|है|हाय|हेलो|ओके|ओये)"
_AGENT_PATTERNS = {
    "ada": r"(?:ada|ayda|aida|eda|eida|aada|adda|adaa|अदा|एडा|आदा|ऐडा)",
    "leon": r"(?:leon|लीयन|लियोन)",
    "wesker": r"(?:wesker|वेस्कर)",
    "dimitrescu": r"(?:(?:lady\s+)?dimitrescu|डिमीट्रेस्कू|दिमित्रेस्कु)",
    "doom": r"(?:(?:doctor|dr\.?)\s+doom|doom|डॉक्टर\s+डूम|डूम)",
    "jarvis": r"(?:jarvis|j\.a\.r\.v\.i\.s\.?|जार्विस)",
    "arya": r"(?:arya|आर्या)",
}
_WAKE_NAME = "(?:" + "|".join(_AGENT_PATTERNS.values()) + ")"
WAKE_REGEX = re.compile(
    rf'^\s*(?:(?:uh|um|ah|er|well)[\s,]+)?{_WAKE_GREET}[\s,.:;!?-]+(?P<agent_greet>{_WAKE_NAME})(?![\w\u0900-\u097F])',
    re.IGNORECASE
)

# Short filler phrases that should never be dispatched as standalone LLM directives
_FILLER_TAILS = {
    "i think", "i mean", "you know", "yeah", "yes", "no", "ok", "okay", "hmm", "uh", "um",
    "like", "well", "so", "actually", "wait", "hold on", "one sec", "ada", "hey ada",
    "ai assistant", "ada is an ai assistant",
}


def detect_wake_agent(phrase: str) -> str:
    """Returns canonical squad agent id ('ada', 'leon', 'wesker', 'dimitrescu', 'jarvis', 'arya')."""
    txt = (phrase or "").strip()
    for agent_id, pat in _AGENT_PATTERNS.items():
        if re.search(rf'(?<![\w\u0900-\u097F]){pat}(?![\w\u0900-\u097F])', txt, re.IGNORECASE):
            return agent_id
    return "ada"

# Known Whisper phantom hallucinations on silence / low-volume noise
HALLUCINATION_BLACK_LIST = {
    "thank you", "thank you.", "thank you very much.", "thanks for watching",
    "thanks for watching!", "subtitles by", "subtitle by", "please subscribe",
    "please subscribe.", "bye.", "you", "mbc", "amara.org", "...", "here you go", "here you go."
}

# Per-agent spoken wake greetings (each squad member responds as themselves, never as ADA)
AGENT_WAKE_RESPONSES = {
    "leon": "Leon here. What's the mission?",
    "wesker": "Wesker speaking. Make it quick.",
    "dimitrescu": "Lady Dimitrescu at your service, darling.",
    "doom": "Doom listens. Speak wisely.",
    "jarvis": "At your service, sir.",
    "arya": "Haan Boss, bolo!",
}

# Pre-rendered natural studio responses in Sonia HD persona (for ADA)
WAKE_RESPONSES = [
    ("yes_boss_1.wav", "Yes, Boss?"),
    ("yes_boss_2.wav", "Yeah, Boss?"),
    ("yes_boss_1.wav", "Yes, Boss?"),
    ("yes_boss_2.wav", "Yeah, Boss?"),
    ("yes_boss_3.wav", "At your service, Boss."),
    ("yes_boss_4.wav", "I'm here, Boss."),
    ("yes_boss_5.wav", "Listening, Boss.")
]

def calculate_rms(raw_pcm: bytes) -> float:
    """Calculates root-mean-square audio energy of 16-bit PCM buffer in <2ms."""
    if not raw_pcm:
        return 0.0
    count = len(raw_pcm) // 2
    if count == 0:
        return 0.0
    shorts = struct.unpack(f"<{count}h", raw_pcm[:count * 2])
    sum_sq = sum(s * s for s in shorts)
    return math.sqrt(sum_sq / count)

class WakeWordService:
    def __init__(
        self,
        on_wake_detected: Optional[Callable[[str, str, str], None]] = None,
        on_listening_state: Optional[Callable[[str], None]] = None,
        on_directive_ready: Optional[Callable[[str], None]] = None,
        on_barge_in: Optional[Callable[[], None]] = None,
    ):
        self.on_wake_detected = on_wake_detected
        self.on_listening_state = on_listening_state
        self.on_directive_ready = on_directive_ready
        self.on_barge_in = on_barge_in

        self.recognizer = sr.Recognizer()
        # Disable dynamic decay: it collapsed energy_threshold down to ~1e-7 in quiet rooms,
        # trapping the listener on ambient noise and starving real "Hey ADA" triggers.
        self.recognizer.dynamic_energy_threshold = False
        self.recognizer.energy_threshold = 140.0
        self.recognizer.pause_threshold = 0.7
        self.recognizer.phrase_threshold = 0.2
        self.recognizer.non_speaking_duration = 0.45

        self.microphone: Optional[sr.Microphone] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self.is_running = False
        self.is_speaking = False  # Enables elevated-threshold barge-in check during TTS
        self.groq_api_key = os.getenv("GROQ_API_KEY", "")
        self.false_trigger_count = 0
        self.wake_trigger_count = 0
        self._oww_model = self._init_openwakeword()

        # Sound directory paths
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.wake_sound_dir = os.path.join(base_dir, "backend", "voice", "wake_responses")

    @staticmethod
    def _init_openwakeword():
        """Initializes local ONNX openWakeWord model when installed and models exist."""
        try:
            from openwakeword.model import Model
            return Model()
        except Exception:
            return None

    def _check_local_openwakeword(self, raw_pcm_16k: bytes, threshold: float = 0.55) -> bool:
        """Evaluates local ONNX openWakeWord confidence across 1280-sample frames when available."""
        if not self._oww_model or not raw_pcm_16k:
            return False
        try:
            import numpy as np
            pcm_arr = np.frombuffer(raw_pcm_16k, dtype=np.int16)
            step = 1280
            for idx in range(0, len(pcm_arr) - step + 1, step):
                chunk = pcm_arr[idx : idx + step]
                preds = self._oww_model.predict(chunk)
                if any(float(score) >= threshold for score in preds.values()):
                    return True
        except Exception:
            return False
        return False

    def play_oral_acknowledgement(self) -> str:
        """Plays a pre-rendered Sonia HD verbal greeting ('Yes, Boss?' / 'Yeah, Boss?')."""
        choice_file, text = random.choice(WAKE_RESPONSES)
        wav_path = os.path.join(self.wake_sound_dir, choice_file)
        app_logger.info(f"[WakeWord] Playing verbal response: '{text}' ({choice_file})")

        try:
            if os.path.exists(wav_path):
                # Play synchronously on the background daemon thread
                winsound.PlaySound(wav_path, winsound.SND_FILENAME)
            else:
                app_logger.warning(f"[WakeWord] Wav not found: {wav_path}")
        except Exception as e:
            app_logger.error(f"[WakeWord] Audio playback error: {e}")

        return text

    def set_speaking(self, speaking: bool):
        """Pauses listener while ADA speaks to prevent acoustic self-triggering."""
        self.is_speaking = speaking
        app_logger.debug(f"[WakeWord] Speaking state set to: {speaking}")

    def _transcribe_audio(self, audio_data: sr.AudioData) -> str:
        """Transcribes audio using Groq Whisper (~150ms) or Google Speech fallback."""
        raw_pcm = audio_data.get_raw_data()
        rms = calculate_rms(raw_pcm)
        app_logger.debug(f"[WakeWord] Captured audio chunk RMS: {rms:.1f}")
        if rms < 90:
            # Ambient room murmur, distant speech, fan noise - ignore completely
            return ""

        wav_bytes = audio_data.get_wav_data(convert_rate=16000, convert_width=2)

        # 1. Shared cooldown-aware STT router (avoids hammering 429'd Whisper models)
        if self.groq_api_key:
            try:
                from backend.voice.stt_router import stt_router

                res = stt_router.transcribe(
                    wav_bytes,
                    hint_mime="audio/wav",
                    prefer_accuracy=False,
                    skip_google_fallback=True,
                )
                text = (res.get("transcript") or "").strip()
                if text.lower().rstrip(".!?,") in HALLUCINATION_BLACK_LIST or len(text) < 3:
                    return ""
                if text:
                    return text
            except Exception as e:
                app_logger.debug(f"[WakeWord] STTRouter notice: {e}")

        # 2. Fallback: Free Google Speech Recognizer (en-IN handles English + Hinglish well)
        try:
            text = self.recognizer.recognize_google(audio_data, language=os.getenv("ADA_GOOGLE_STT_LANG", "en-IN"))
            return (text or "").strip()
        except Exception:
            return ""

    def _listen_loop(self):
        """Continuous background thread listening to default OS microphone."""
        app_logger.info("[WakeWord] Background microphone listener thread started.")

        try:
            self.microphone = sr.Microphone()
            with self.microphone as source:
                app_logger.info("[WakeWord] Calibrating microphone for ambient room acoustics...")
                self.recognizer.adjust_for_ambient_noise(source, duration=0.8)
                # Clamp threshold to a sane floor/ceiling so quiet rooms never collapse to ~1e-7
                # and softer laptop mics (often 90-250 RMS) are still heard reliably.
                self.recognizer.energy_threshold = max(120.0, min(800.0, float(self.recognizer.energy_threshold)))
                app_logger.info(f"[WakeWord] Calibrated. Baseline energy threshold: {self.recognizer.energy_threshold:.1f}")
        except Exception as e:
            app_logger.error(f"[WakeWord] Failed to initialize microphone: {e}")
            self.is_running = False
            return

        while not self._stop_event.is_set():
            # Yield microphone & Groq Whisper quota to Skydive Live when active
            try:
                from backend.skydive.live_agent import skydive_live_session

                if skydive_live_session.active:
                    time.sleep(0.25)
                    continue
            except Exception:
                pass
            try:
                with self.microphone as source:
                    audio = self.recognizer.listen(
                        source,
                        timeout=0.8 if self.is_speaking else 1.0,
                        phrase_time_limit=2.5 if self.is_speaking else 5.0,
                    )
            except sr.WaitTimeoutError:
                continue
            except Exception as e:
                app_logger.debug(f"[WakeWord] Listen capture error: {e}")
                time.sleep(0.1)
                continue

            # Energy gate + optional barge-in threshold when ADA is speaking
            raw_16k = audio.get_raw_data(convert_rate=16000, convert_width=2)
            rms_val = calculate_rms(raw_16k)
            if self.is_speaking:
                if rms_val < max(650.0, float(getattr(self.recognizer, "energy_threshold", 350)) * 1.8):
                    continue

            # Optional fast local ONNX pre-check (if openWakeWord is loaded)
            oww_hit = self._check_local_openwakeword(raw_16k)

            # Transcribe phrase (always extract tail directive if spoken in one breath)
            transcript = self._transcribe_audio(audio)
            if not transcript and not oww_hit:
                continue

            match = WAKE_REGEX.search(transcript) if transcript else None
            if match or oww_hit:
                self.wake_trigger_count += 1
                wake_phrase = match.group(0).strip() if match else "Hey ADA"
                self.last_wake_agent = detect_wake_agent(wake_phrase) if match else "ada"
                directive = transcript[match.end():].strip().lstrip(",.-: ") if match else ""
                if self.is_speaking:
                    app_logger.info("[WakeWord] Barge-in wake word detected while ADA speaking!")
                    self.is_speaking = False
                    try:
                        winsound.PlaySound(None, 0)
                    except Exception:
                        pass
                    if self.on_barge_in:
                        try:
                            self.on_barge_in()
                        except Exception:
                            pass
                app_logger.info(f"[WakeWord] *** WAKE WORD DETECTED: '{wake_phrase}' (agent={self.last_wake_agent}) | Tail Directive: '{directive}' ***")

                if directive.lower().rstrip(".!?,") in HALLUCINATION_BLACK_LIST:
                    directive = ""

                self._respond_and_listen_for_directive(wake_phrase, direct_command=directive)
            elif transcript:
                self.false_trigger_count += 1

        app_logger.info("[WakeWord] Background microphone listener thread stopped.")

    def _respond_and_listen_for_directive(self, wake_phrase: str, direct_command: str = ""):
        """Verbally acknowledges in Sonia HD, expands UI, then executes or listens for command."""
        self.set_speaking(True)
        active_agent = getattr(self, "last_wake_agent", "ada")

        # Pick agent-specific response text (only ADA uses her pre-rendered Sonia WAV)
        if active_agent in AGENT_WAKE_RESPONSES:
            choice_file = None
            oral_text = AGENT_WAKE_RESPONSES[active_agent]
        else:
            choice_file, oral_text = random.choice(WAKE_RESPONSES)
        wav_path = os.path.join(self.wake_sound_dir, choice_file) if choice_file else ""

        # 1. Notify frontend UI to expand into active listening mode (and show the called agent)
        if self.on_wake_detected:
            try:
                self.on_wake_detected(wake_phrase, direct_command, oral_text)
            except Exception as ex:
                app_logger.error(f"[WakeWord] Callback error: {ex}")

        # 2. Speak ADA's pre-rendered "Yes, Boss?" WAV synchronously (non-ADA agents speak via frontend TTS in their own voice)
        if wav_path:
            try:
                if os.path.exists(wav_path):
                    winsound.PlaySound(wav_path, winsound.SND_FILENAME)
            except Exception as e:
                app_logger.error(f"[WakeWord] Audio playback error: {e}")

        # Brief delay to let audio buffer finish playing before mic opens
        # (non-ADA agents speak via Electron TTS asynchronously, so hold mute longer to prevent self-triggering)
        time.sleep(0.35 if wav_path else 3.0)
        self.set_speaking(False)

        # If user spoke a REAL directive directly in one breath (e.g. "Hey Ada lock my laptop")
        direct_clean = WAKE_REGEX.sub('', direct_command).strip().strip(",.-: ")
        direct_low = direct_clean.lower().rstrip(".!?,")
        if direct_clean and len(direct_clean.split()) >= 2 and direct_low not in _FILLER_TAILS:
            app_logger.info(f"[WakeWord] Direct command dispatched immediately: '{direct_clean}'")
            if self.on_directive_ready:
                self.on_directive_ready(direct_clean)
            return

        # Otherwise, user just said "Hey Ada" -> update UI to "Listening to you, Boss..." and listen!
        if self.on_listening_state:
            try:
                self.on_listening_state("Listening to you, Boss...")
            except Exception as ex:
                app_logger.error(f"[WakeWord] Callback error: {ex}")

        # 4. Now listen for the user's spoken command!
        self._listen_for_followup()

    def _listen_for_followup(self):
        """Actively waits and listens for user's command after wake word is spoken."""
        app_logger.info("[WakeWord] Awaiting spoken command from user...")
        if not self.microphone:
            return

        def _clear_listening():
            if self.on_listening_state:
                try:
                    self.on_listening_state("idle")
                except Exception:
                    pass

        try:
            with self.microphone as source:
                # Active listening window: up to 6.5s timeout, up to 12s speech
                followup_audio = self.recognizer.listen(
                    source,
                    timeout=6.5,
                    phrase_time_limit=12.0
                )

            followup_text = self._transcribe_audio(followup_audio)
            if not followup_text:
                _clear_listening()
                return

            # If the user switched to another agent (e.g. "Hey Wesker" -> "Hey Leon"), hand off cleanly!
            follow_match = WAKE_REGEX.search(followup_text)
            if follow_match:
                new_phrase = follow_match.group(0).strip()
                new_agent = detect_wake_agent(new_phrase)
                new_tail = followup_text[follow_match.end():].strip().lstrip(",.-: ")
                if new_agent != getattr(self, "last_wake_agent", "ada") or new_tail:
                    self.last_wake_agent = new_agent
                    self.wake_trigger_count += 1
                    app_logger.info(f"[WakeWord] Switched wake agent during follow-up: '{new_phrase}' (agent={new_agent}) | Tail: '{new_tail}'")
                    self._respond_and_listen_for_directive(new_phrase, direct_command=new_tail)
                    return

            # Clean any accidental repetition of wake phrase
            clean_directive = WAKE_REGEX.sub('', followup_text).strip().strip(",.-: ")
            if not clean_directive or clean_directive.lower() in ["hey ada", "ada", "hey", "hello", "hi"]:
                app_logger.info(f"[WakeWord] Follow-up ignored as pure wake repetition: '{followup_text}'")
                _clear_listening()
                return

            if len(clean_directive) > 2 and clean_directive.lower() not in HALLUCINATION_BLACK_LIST:
                app_logger.info(f"[WakeWord] Follow-up directive heard: '{clean_directive}'")
                if self.on_directive_ready:
                    self.on_directive_ready(clean_directive)
                else:
                    _clear_listening()
            else:
                app_logger.info(f"[WakeWord] Follow-up disregarded as non-directive: '{clean_directive}'")
                _clear_listening()
        except sr.WaitTimeoutError:
            app_logger.info("[WakeWord] Follow-up timed out without speech.")
            _clear_listening()
        except Exception as e:
            app_logger.debug(f"[WakeWord] Follow-up capture error: {e}")
            _clear_listening()

    def start(self):
        """Starts the background wake word listener."""
        if self.is_running:
            return
        self._stop_event.clear()
        self.is_running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True, name="AdaWakeWordDaemon")
        self._thread.start()
        app_logger.info("[WakeWord] Service started.")

    def stop(self):
        """Stops the background wake word listener."""
        if not self.is_running:
            return
        self._stop_event.set()
        self.is_running = False
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        app_logger.info("[WakeWord] Service stopped.")

    def status(self) -> dict:
        return {
            "running": self.is_running,
            "speaking": self.is_speaking,
            "engine": "openwakeword+whisper" if self._oww_model else "rms+whisper",
            "energy_threshold": getattr(self.recognizer, "energy_threshold", 0),
            "wake_triggers": self.wake_trigger_count,
            "non_wake_speech_filtered": self.false_trigger_count,
            "last_agent": getattr(self, "last_wake_agent", "ada"),
        }
