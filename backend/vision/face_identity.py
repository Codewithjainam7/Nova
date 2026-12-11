"""
Local Face Detection & Identity Engine for ADA.
Uses OpenCV 5.0+ YuNet (FaceDetectorYN) and SFace (FaceRecognizerSF) ONNX models
for fast offline face enrollment and multi-person recognition at system startup
or on-demand voice command ("who is here", "greet my sir").
"""

import asyncio
import atexit
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import cv2
import numpy as np

from backend.core.logger import app_logger

VISION_DIR = Path(__file__).resolve().parent
MODELS_DIR = VISION_DIR / "models"
FACES_DIR = VISION_DIR.parent / "memory" / "faces"
PROJECT_FACES_DIR = VISION_DIR.parent.parent / "known_faces"
GALLERY_FILE = FACES_DIR / "face_gallery.json"
DEFAULT_WATCH_DIRS = (PROJECT_FACES_DIR,)

_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
_MENTOR_TOKENS = {
    "sir", "maam", "ma'am", "madam", "mam", "professor", "prof",
    "dr", "teacher", "mentor", "faculty", "dean", "hod", "principal",
}
_NON_PERSON_TOKENS = {
    "screencapture", "screenshot", "whatsapp", "istockphoto", "shutterstock",
    "unsplash", "pexels", "pixabay", "freepik", "getty", "adobe",
    "wireframe", "mockup", "template", "dashboard", "landing", "mobile",
    "desktop", "analytics", "assignment", "reports", "report", "settings",
    "workers", "localhost", "openrouter", "viewform", "docs", "google",
    "waste", "clean", "trash", "garbage", "collage", "wallpaper", "logo",
    "banner", "diagram", "chart", "graph", "preview", "temp", "tmp",
    "test", "img", "dsc", "pxl", "dcim", "vid", "mvimg", "burst",
    "edited", "untitled", "image", "photo", "pic", "picture", "download",
    "file", "scan", "camera", "frame", "unnamed", "avatar", "profile",
    "thumbnail", "icon", "cover", "poster", "slide", "meme",
}

YUNET_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
SFACE_MODEL = MODELS_DIR / "face_recognition_sface_2021dec.onnx"

YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
SFACE_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx"

COSINE_THRESHOLD = 0.363  # Official OpenCV SFace cosine match threshold

FACE_GREET_TRIGGERS = (
    "who is here", "who's here", "whose here",
    "who is with me", "who's with me", "whose with me",
    "who is next to me", "who is beside me", "who is near me",
    "who is standing", "who is sitting", "who is in front",
    "who is there", "who is on camera", "who is this", "who are they",
    "see who is", "see who", "check camera", "look at camera", "look through camera",
    "recheck camera", "re-check camera", "check camera again", "scan again", "look again",
    "detect face", "detect faces",
    "greet my sir", "greet sir", "greet my friend", "greet my friends",
    "greet them", "greet him", "greet her",
    "say hello to", "say hi to", "introduce yourself",
    "recognize face", "recognise face", "scan face", "identify who",
)


def is_face_greet_query(query: str) -> bool:
    """Returns True when a user query asks ADA to check the camera and recognize/greet people."""
    q = (query or "").lower().strip()
    if not q:
        return False
    if q in ("check again", "checkagain", "recheck", "re-check", "recheck camera", "check camera again"):
        return True
    if any(trigger in q for trigger in FACE_GREET_TRIGGERS):
        return True
    if "greet " in q and not any(m in q for m in ("msg ", "message ", "whatsapp", "instagram", "insta", "telegram")):
        return True
    return False


def parse_face_enroll_query(query: str) -> Optional[Dict[str, str]]:
    """Extracts target person name, role, and honorific from voice/text face enrollment requests."""
    raw = (query or "").strip()
    if not raw:
        return None
    patterns = [
        r"(?:remember|save|enroll|register|store)\s+(?:this\s+(?:person|face|sir|ma'?am|friend)|me)\s+as\s+(.+?)(?:[.!?]+$|$)",
        r"(?:enroll|register|save)\s+face\s+(?:for|of|as)\s+(.+?)(?:[.!?]+$|$)",
        r"(?:this\s+is)\s+(.+?)(?:,?\s+(?:remember|save)\s+(?:him|her|them|this\s+face)|[.!?]+$|$)",
    ]
    matched_raw = None
    is_self = bool(re.search(r"\bremember\s+me\s+as\b", raw, re.IGNORECASE))
    for idx, pat in enumerate(patterns):
        m = re.search(pat, raw, re.IGNORECASE)
        if m and (idx < 2 or "remember" in raw.lower() or "save" in raw.lower()):
            matched_raw = m.group(1).strip(" .,!?\"'")
            break
    if not matched_raw:
        return None

    # Clean trailing filler like "please", "on camera", "in gallery"
    cleaned = re.sub(r"\b(?:please|fast|quickly|on\s+camera|in\s+gallery|right\s+now)\b", "", matched_raw, flags=re.IGNORECASE).strip(" ,.-")
    if not cleaned:
        return None

    low = cleaned.lower()
    if is_self or low in ("me", "boss", "jainam", "jainam jain"):
        role = "owner"
        honorific = "Boss"
        name = "Jainam" if is_self and low in ("me", "boss") else cleaned.title()
    elif re.search(r"\b(sir|maam|ma'am|mam|prof|professor|dr)\b", low):
        role = "sir"
        honorific = re.sub(r"\bmaam\b", "Ma'am", cleaned, flags=re.IGNORECASE).title().replace("Ma'Am", "Ma'am")
        name = honorific
    else:
        role = "friend"
        honorific = cleaned.title()
        name = honorific

    return {"name": name, "role": role, "honorific": honorific}


def _format_name_list(names: List[str]) -> str:
    clean = [n for n in names if n]
    if len(clean) <= 1:
        return clean[0] if clean else ""
    if len(clean) == 2:
        return f"{clean[0]} and {clean[1]}"
    return f"{', '.join(clean[:-1])} and {clean[-1]}"


def build_person_greeting(
    recognized: List[Dict[str, Any]],
    unknown_count: int = 0,
    now: Optional[datetime] = None,
) -> str:
    """
    Synthesizes a natural, role-aware greeting from ADA for whoever is visible on camera.
    Supports Owner (Jainam/Boss), Mentors/Sir (respectful formal tone), Friends, and guests.
    """
    dt = now or datetime.now()
    hour = dt.hour
    if 0 <= hour < 5:
        time_prefix = "Burning the midnight oil"
        salutation = "Good evening"
    elif 5 <= hour < 12:
        time_prefix = "Good morning"
        salutation = "Good morning"
    elif 12 <= hour < 17:
        time_prefix = "Good afternoon"
        salutation = "Good afternoon"
    else:
        time_prefix = "Good evening"
        salutation = "Good evening"

    if not recognized and unknown_count == 0:
        if 0 <= hour < 5:
            return "Burning the midnight oil tonight, Boss? ADA is online and all subsystems are green."
        return f"{salutation}, Boss. All local subsystems are online. What are we working on?"

    if not recognized and unknown_count > 0:
        return "I see someone on camera whom I haven't learned yet, Boss — share their name and photo so I can greet them by name."

    owners = [p for p in recognized if (p.get("role") or "").lower() == "owner"]
    mentors = [p for p in recognized if (p.get("role") or "").lower() in ("sir", "mentor", "faculty", "professor", "manager")]
    friends = [p for p in recognized if (p.get("role") or "").lower() not in ("owner", "sir", "mentor", "faculty", "professor", "manager")]

    parts: List[str] = []

    if mentors:
        mentor_names = _format_name_list([(m.get("honorific") or m.get("name") or "Sir") for m in mentors])
        if owners:
            parts.append(f"{salutation}, Jainam, and a very warm welcome to {mentor_names}!")
        else:
            parts.append(f"{salutation}, {mentor_names}! Welcome. I am ADA, Jainam's AI operating assistant.")
        if friends:
            friend_names = _format_name_list([(f.get("honorific") or f.get("name")) for f in friends])
            parts.append(f"Great to see {friend_names} here as well.")
        else:
            parts.append("It's an honor to meet you.")
    elif friends:
        friend_names = _format_name_list([(f.get("honorific") or f.get("name")) for f in friends])
        if owners:
            parts.append(f"{salutation}, Boss — and hey {friend_names}! Great to have you here.")
        else:
            parts.append(f"Hey {friend_names}! {salutation}, I'm ADA — Jainam's AI assistant.")
    elif owners:
        owner_label = owners[0].get("honorific") or "Boss"
        if 0 <= hour < 5:
            parts.append(f"{time_prefix}, {owner_label}? Face verified — all subsystems are ready.")
        else:
            parts.append(f"{salutation}, {owner_label}! Face verified and all subsystems are ready.")

    return " ".join(parts)


def _format_honorific_label(raw_label: str) -> str:
    """Formats a filename-derived name/honorific cleanly while preserving custom casing."""
    has_mixed_case = any(c.isupper() for c in raw_label) and any(c.islower() for c in raw_label)
    formatted_words: List[str] = []
    for word in raw_label.split():
        low_clean = re.sub(r"[^a-z']", "", word.lower())
        if low_clean in ("maam", "ma'am"):
            formatted_words.append("Ma'am")
        elif low_clean in ("dr", "mr", "ms", "mrs", "prof"):
            dot = "." if word.endswith(".") else ""
            formatted_words.append(low_clean.capitalize() + dot)
        elif has_mixed_case:
            formatted_words.append(word.replace("Ma'Am", "Ma'am"))
        else:
            parts = [
                ("'".join(seg[:1].upper() + seg[1:].lower() if seg else "" for seg in sub.split("'")))
                for sub in word.split("-")
            ]
            formatted_words.append("-".join(parts))
    return " ".join(formatted_words)


def parse_person_filename(path: Union[str, Path]) -> Optional[Dict[str, str]]:
    """
    Parses an image filename into an identity/honorific spec when the filename
    represents what ADA should call the person (e.g. 'Rajat Sir.jpeg', 'Neha Ma'am.png').
    Returns None for screenshots, wireframes, camera DCIM names, or stock downloads.
    """
    p = Path(path)
    if p.suffix.lower() not in _IMAGE_EXTENSIONS:
        return None
    raw_stem = p.stem.strip()
    if not raw_stem or raw_stem.startswith((".", "~")):
        return None

    if re.search(r"\b\d{3,4}x\d{3,4}\b|\d{4,}", raw_stem, re.IGNORECASE):
        return None
    raw_tokens = [t.lower() for t in re.split(r"[\s_\-]+", raw_stem) if t]
    if any(tok in _NON_PERSON_TOKENS for tok in raw_tokens):
        return None

    cleaned = raw_stem
    for _ in range(3):
        updated = re.sub(
            r"(?:\s*-\s*copy|\s+copy|\s*\(\d+\)|\s*\[\d+\]|\s*#\d+|[-_]\d+|\s+\d{1,2})$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip()
        if updated == cleaned:
            break
        cleaned = updated

    cleaned = re.sub(r"_+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ._-")
    if not cleaned or any(ch.isdigit() for ch in cleaned):
        return None
    if not re.fullmatch(r"[A-Za-z\s.'\-]+", cleaned):
        return None

    words = [w for w in cleaned.split() if re.search(r"[A-Za-z]", w)]
    letter_count = sum(ch.isalpha() for ch in cleaned)
    if letter_count < 2 or not (1 <= len(words) <= 4):
        return None
    if any(re.sub(r"[^a-z]", "", w.lower()) in _NON_PERSON_TOKENS for w in words):
        return None

    label = _format_honorific_label(cleaned)
    words_low = [re.sub(r"[^a-z']", "", w.lower()) for w in label.split()]
    if "jainam" in words_low or "boss" in words_low:
        role = "owner"
        honorific = "Boss" if label.lower() in ("jainam", "boss") else label
        person_name = "Jainam" if label.lower() == "jainam" else label
    elif any(w in _MENTOR_TOKENS for w in words_low):
        role = "sir"
        honorific = label
        person_name = label
    else:
        role = "friend"
        honorific = label
        person_name = label

    return {
        "key": label.lower(),
        "name": person_name,
        "role": role,
        "honorific": honorific,
    }


_VIRTUAL_CAMERA_RE = re.compile(
    r"\b(windows virtual camera|virtual camera|virtual webcam|vcam|link to windows|phone link|cross device|"
    r"droidcam|iriun|epoccam|ivcam|obs[\s-]*virtual|snap camera|manycam|splitcam|youcam|chromacam|reincubate)\b",
    re.IGNORECASE,
)
_WIN_VIDEO_DEV_CACHE: Tuple[float, List[str]] = (0.0, [])


def _enumerate_windows_video_devices() -> List[str]:
    """Lists Windows video capture friendly names cleanly via WinRT without opening any camera."""
    if sys.platform != "win32":
        return []
    global _WIN_VIDEO_DEV_CACHE
    now = time.time()
    cached_ts, cached_names = _WIN_VIDEO_DEV_CACHE
    if cached_names and (now - cached_ts) < 30.0:
        return list(cached_names)

    def _query_sync() -> List[str]:
        from winsdk.windows.devices.enumeration import DeviceClass, DeviceInformation

        async def _gather() -> List[str]:
            devs = await DeviceInformation.find_all_async(DeviceClass.VIDEO_CAPTURE)
            return [str(getattr(d, "name", "") or "") for d in devs]

        return asyncio.run(_gather())

    names: List[str] = []
    try:
        try:
            asyncio.get_running_loop()
            in_loop = True
        except RuntimeError:
            in_loop = False
        if in_loop:
            with ThreadPoolExecutor(max_workers=1) as pool:
                names = pool.submit(_query_sync).result(timeout=4.0)
        else:
            names = _query_sync()
    except Exception:
        return []

    _WIN_VIDEO_DEV_CACHE = (now, list(names))
    return names


def _resolve_physical_camera_index(camera_index: int = 0) -> Optional[int]:
    """Ensures Windows virtual/phone-link cameras are never auto-opened by OpenCV."""
    if sys.platform != "win32":
        return camera_index
    names = _enumerate_windows_video_devices()
    if not names:
        return camera_index
    if 0 <= camera_index < len(names) and not _VIRTUAL_CAMERA_RE.search(names[camera_index] or ""):
        return camera_index
    for idx, name in enumerate(names):
        if name and not _VIRTUAL_CAMERA_RE.search(name):
            return idx
    return None


class FaceIdentityEngine:
    """
    Local face enrollment and multi-person recognition engine backed by OpenCV YuNet & SFace.
    Thread-safe cached gallery + non-locking latest-frame support for Electron/WebRTC coexistence.
    """

    def __init__(
        self,
        gallery_path: Path = GALLERY_FILE,
        sync_profile: Optional[bool] = None,
        watch_dirs: Optional[Sequence[Union[str, Path]]] = None,
    ):
        self.gallery_path = Path(gallery_path)
        is_default_gallery = self.gallery_path.resolve() == GALLERY_FILE.resolve()
        self.sync_profile = is_default_gallery if sync_profile is None else bool(sync_profile)
        if watch_dirs is not None:
            self.watch_dirs = [Path(d) for d in watch_dirs]
        elif is_default_gallery:
            self.watch_dirs = [Path(d) for d in DEFAULT_WATCH_DIRS]
        else:
            self.watch_dirs = []
        self._sync_lock = threading.RLock()
        self._live_cam_lock = threading.Lock()
        self._live_cap = None
        self._live_cap_ts: float = 0.0
        self._live_cap_timer: Optional[threading.Timer] = None
        atexit.register(self.stop_live_webcam)
        self._last_watch_sig: Optional[Tuple[Any, ...]] = None
        self._detector = None
        self._recognizer = None
        self._latest_frame_bytes: Optional[bytes] = None
        self._latest_frame_ts: float = 0.0
        os.makedirs(self.gallery_path.parent, exist_ok=True)
        os.makedirs(MODELS_DIR, exist_ok=True)

    @staticmethod
    def _vec_cosine(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
        a = np.asarray(vec_a, dtype=np.float32).flatten()
        b = np.asarray(vec_b, dtype=np.float32).flatten()
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        return float(np.dot(a, b) / denom) if denom > 1e-8 else -1.0

    @classmethod
    def _append_unique_embedding(cls, existing: Sequence[List[float]], new_vec: List[float]) -> List[List[float]]:
        embs = list(existing or [])
        if not any(cls._vec_cosine(e, new_vec) >= 0.985 for e in embs):
            embs.append(new_vec)
        return embs[-8:]

    def _sync_profile_identity(
        self,
        spec: Dict[str, str],
        source_filename: str,
        old_key: Optional[str] = None,
    ):
        """Updates profile_store contact / alias metadata when watch-folder images change."""
        if not self.sync_profile:
            return
        try:
            from backend.memory.profile_store import profile_store

            new_name = spec["name"]
            new_role = spec["role"]
            new_honorific = spec["honorific"]
            if new_role == "owner":
                return

            aliases: List[str] = []
            if old_key and old_key != spec["key"]:
                profile = profile_store.get_profile()
                contacts = profile.get("contacts", {})
                old_entry = contacts.get(old_key)
                if old_entry:
                    notes = str(old_entry.get("notes", ""))
                    if notes.startswith("Enrolled visual profile"):
                        aliases = [old_key] + list(old_entry.get("aliases", []))
                        contacts.pop(old_key, None)
                        profile_store.save_profile(profile)
                    else:
                        profile_store.upsert_contact(
                            old_entry.get("name", old_key),
                            aliases=[new_name.lower()],
                        )
                        return

            profile_store.upsert_contact(
                new_name,
                alias=new_honorific,
                role=new_role,
                aliases=aliases or None,
                notes=f"Enrolled visual profile from known_faces/{source_filename}.",
            )
        except Exception as e:
            app_logger.debug(f"[FaceIdentity] Profile contact sync skipped: {e}")

    @staticmethod
    def _pick_primary_face(feats: Sequence[Tuple[np.ndarray, np.ndarray]]) -> Optional[Tuple[np.ndarray, np.ndarray, float]]:
        """Picks the highest-quality primary portrait face (weighted by detector confidence and area)."""
        if not feats:
            return None

        def _quality(pair: Tuple[np.ndarray, np.ndarray]) -> Tuple[int, float]:
            row = pair[0]
            if isinstance(row, np.ndarray) and row.size >= 4:
                area = max(1.0, float(row[2] * row[3]))
                det = float(row[-1]) if row.size >= 15 else 1.0
                return (1 if det >= 0.78 else 0, area * (det ** 2))
            return (1, 1.0)

        best_row, best_vec = max(feats, key=_quality)
        best_det = float(best_row[-1]) if isinstance(best_row, np.ndarray) and best_row.size >= 15 else 1.0
        return best_row, best_vec, best_det

    def _extract_primary_face_feature(self, frame_bgr: np.ndarray) -> Optional[np.ndarray]:
        """Extracts the primary face embedding, auto-rotating sideways portrait photos upright."""
        if frame_bgr is None:
            return None
        feats = self.extract_face_features(frame_bgr)
        picked = self._pick_primary_face(feats)
        best_vec = picked[1] if picked is not None else None
        best_det = picked[2] if picked is not None else 0.0

        # Auto-recover sideways/rotated portrait uploads (e.g. EXIF-stripped 90deg mobile photos)
        if (best_vec is None or best_det < 0.85) and min(frame_bgr.shape[:2]) >= 64:
            for rot_code in (cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180):
                rot_frame = cv2.rotate(frame_bgr, rot_code)
                r_feats = self.extract_face_features(rot_frame)
                r_picked = self._pick_primary_face(r_feats)
                if r_picked is not None and r_picked[2] > best_det:
                    best_vec = r_picked[1]
                    best_det = r_picked[2]
                    if best_det >= 0.90:
                        break
        return best_vec

    def sync_named_image_folder(self) -> Dict[str, Any]:
        """
        Incrementally syncs person photos from watched folders using each image's filename
        as what ADA calls them (e.g. 'Rajat Sir.jpeg' -> honorific 'Rajat Sir', role 'sir').
        Handles additions, multi-sample photos, in-place edits, and renames seamlessly.
        """
        if not self.watch_dirs:
            return {"status": "no_watch_dirs", "changes": 0}

        with self._sync_lock:
            cur_files: Dict[str, Dict[str, Any]] = {}
            sigs: List[Tuple[str, str, int, int]] = []
            for wdir in self.watch_dirs:
                if not wdir.exists() or not wdir.is_dir():
                    continue
                try:
                    entries = sorted(os.scandir(wdir), key=lambda e: e.name.lower())
                except OSError:
                    continue
                for entry in entries:
                    if not entry.is_file():
                        continue
                    parsed = parse_person_filename(entry.path)
                    if parsed is None:
                        continue
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    norm_p = os.path.normcase(str(Path(entry.path).resolve()))
                    if norm_p in cur_files:
                        continue
                    sig = (norm_p, entry.name, int(st.st_mtime_ns), int(st.st_size))
                    sigs.append(sig)
                    cur_files[norm_p] = {
                        "path": entry.path,
                        "filename": entry.name,
                        "mtime_ns": int(st.st_mtime_ns),
                        "size": int(st.st_size),
                        "spec": parsed,
                    }

            cur_sig = tuple(sigs)
            if self._last_watch_sig == cur_sig:
                return {"status": "unchanged", "changes": 0}

            data = self._load_gallery()
            people: Dict[str, Any] = data.setdefault("people", {})
            synced_files: Dict[str, Any] = data.setdefault("synced_files", {})
            ignored_files: Dict[str, Any] = data.setdefault("ignored_files", {})

            removed = {
                np: info
                for np, info in list(synced_files.items())
                if np not in cur_files
            }
            for dead_np in list(ignored_files.keys()):
                if dead_np not in cur_files:
                    ignored_files.pop(dead_np, None)

            # Fast path when persisted manifest already matches disk and every key exists
            if not removed and set(synced_files.keys()) | set(ignored_files.keys()) == set(cur_files.keys()):
                all_fresh = all(
                    (
                        norm_p in synced_files
                        and synced_files[norm_p].get("filename") == fobj["filename"]
                        and synced_files[norm_p].get("mtime_ns") == fobj["mtime_ns"]
                        and synced_files[norm_p].get("size") == fobj["size"]
                        and synced_files[norm_p].get("key") in people
                    ) or (
                        norm_p in ignored_files
                        and ignored_files[norm_p].get("filename") == fobj["filename"]
                        and ignored_files[norm_p].get("mtime_ns") == fobj["mtime_ns"]
                        and ignored_files[norm_p].get("size") == fobj["size"]
                    )
                    for norm_p, fobj in cur_files.items()
                )
                if all_fresh:
                    self._last_watch_sig = cur_sig
                    return {"status": "unchanged", "changes": 0}

            dirty = False
            changes = 0
            consumed_removed: set = set()

            for norm_p, fobj in cur_files.items():
                ig = ignored_files.get(norm_p)
                if ig and ig.get("filename") == fobj["filename"] and ig.get("mtime_ns") == fobj["mtime_ns"] and ig.get("size") == fobj["size"]:
                    continue

                prev_sf = synced_files.get(norm_p)
                if (
                    prev_sf
                    and prev_sf.get("filename") == fobj["filename"]
                    and prev_sf.get("mtime_ns") == fobj["mtime_ns"]
                    and prev_sf.get("size") == fobj["size"]
                    and prev_sf.get("key") in people
                ):
                    continue

                spec = fobj["spec"]
                target_key = spec["key"]

                # Extract face embedding once (reuse cached embedding if only case-renamed on disk)
                if (
                    prev_sf
                    and prev_sf.get("mtime_ns") == fobj["mtime_ns"]
                    and prev_sf.get("size") == fobj["size"]
                    and prev_sf.get("embedding")
                ):
                    vec = prev_sf["embedding"]
                else:
                    frame = self._decode_image(fobj["path"])
                    prim_vec = self._extract_primary_face_feature(frame) if frame is not None else None
                    if prim_vec is None:
                        ignored_files[norm_p] = {
                            "filename": fobj["filename"],
                            "mtime_ns": fobj["mtime_ns"],
                            "size": fobj["size"],
                        }
                        dirty = True
                        continue
                    ignored_files.pop(norm_p, None)
                    vec = prim_vec.flatten().astype(float).tolist()

                old_key: Optional[str] = None
                preserve_existing_meta = False

                # Case A1: Windows capitalization/in-place edit rename on same normalized path
                if prev_sf and prev_sf.get("key") in people:
                    old_key = prev_sf["key"]
                else:
                    # Case A2: Renamed file (previous tracked file disappeared + new file appeared)
                    best_rem_np = None
                    best_rem_sim = -1.0
                    for rem_np, rem_info in removed.items():
                        if rem_np in consumed_removed:
                            continue
                        rem_emb = rem_info.get("embedding")
                        if not rem_emb:
                            rem_key = rem_info.get("key")
                            embs = people.get(rem_key, {}).get("embeddings", []) if rem_key else []
                            rem_emb = embs[0] if embs else None
                        if not rem_emb:
                            continue
                        sim = self._vec_cosine(vec, rem_emb)
                        if sim >= 0.45 and sim > best_rem_sim:
                            best_rem_sim = sim
                            best_rem_np = rem_np

                    if best_rem_np is not None:
                        old_key = removed[best_rem_np].get("key")
                        consumed_removed.add(best_rem_np)
                        synced_files.pop(best_rem_np, None)
                        dirty = True
                    elif target_key in people:
                        # Existing gallery person getting an initial tracking link or another photo
                        if prev_sf is None and spec["role"] == "owner":
                            preserve_existing_meta = True
                        old_key = target_key
                    else:
                        # Check exact-photo match against existing gallery (initial alias link or side-by-side upgrade)
                        best_ex_k = None
                        best_ex_sim = -1.0
                        for ex_k, ex_entry in people.items():
                            embs = ex_entry.get("embeddings", [])
                            if not embs:
                                continue
                            sim = max(self._vec_cosine(vec, e) for e in embs)
                            if sim > best_ex_sim:
                                best_ex_sim = sim
                                best_ex_k = ex_k

                        if best_ex_k and (best_ex_sim >= 0.90 or (best_ex_sim >= 0.45 and best_ex_k in target_key.split())):
                            ex_entry = people[best_ex_k]
                            # Initial seed alias (e.g. Deviii.png -> devisri) vs intentional upgrade (Rajat Sir alongside rajat.jpeg)
                            is_upgrade = (
                                (spec["role"] == "sir" and ex_entry.get("role") == "friend")
                                or len(spec["name"]) > len(str(ex_entry.get("name", "")))
                            )
                            if is_upgrade:
                                old_key = best_ex_k
                            else:
                                old_key = best_ex_k
                                target_key = best_ex_k
                                preserve_existing_meta = True

                # Migrate / upsert entry in gallery["people"]
                migrated_from = None
                if old_key and old_key in people:
                    base_entry = dict(people[old_key])
                    merged_embs = self._append_unique_embedding(base_entry.get("embeddings", []), vec)
                    if old_key != target_key:
                        other_refs = any(
                            np != norm_p and sf.get("key") == old_key
                            for np, sf in synced_files.items()
                        )
                        # If copying a richer name alongside an old file, migrate both synced refs to target_key
                        for sf_np, sf_info in synced_files.items():
                            if sf_np != norm_p and sf_info.get("key") == old_key:
                                sf_info["key"] = target_key
                                other_refs = False
                        if not other_refs:
                            people.pop(old_key, None)
                        if target_key in people:
                            for e in people[target_key].get("embeddings", []):
                                merged_embs = self._append_unique_embedding(merged_embs, e)
                        migrated_from = old_key
                else:
                    merged_embs = [vec]
                    base_entry = {}

                if preserve_existing_meta and target_key in people:
                    final_entry = dict(people[target_key])
                    final_entry["embeddings"] = merged_embs
                    final_entry["updated_at"] = time.time()
                else:
                    final_entry = {
                        "name": spec["name"],
                        "role": spec["role"],
                        "honorific": spec["honorific"],
                        "notes": (
                            base_entry.get("notes")
                            if base_entry.get("notes") and not str(base_entry.get("notes", "")).startswith("Enrolled visual profile")
                            else f"Enrolled visual profile from known_faces/{fobj['filename']}."
                        ),
                        "embeddings": merged_embs,
                        "updated_at": time.time(),
                    }

                people[target_key] = final_entry
                synced_files[norm_p] = {
                    "filename": fobj["filename"],
                    "mtime_ns": fobj["mtime_ns"],
                    "size": fobj["size"],
                    "key": target_key,
                    "embedding": vec,
                }
                if not preserve_existing_meta:
                    self._sync_profile_identity(
                        {**spec, "key": target_key},
                        source_filename=fobj["filename"],
                        old_key=migrated_from,
                    )
                app_logger.info(
                    f"[FaceIdentity] Synced '{fobj['filename']}' -> key='{target_key}' "
                    f"(honorific='{final_entry['honorific']}', role='{final_entry['role']}', "
                    f"samples={len(merged_embs)}{f', migrated_from={migrated_from}' if migrated_from else ''})"
                )
                dirty = True
                changes += 1

            # Drop vanished paths that were not matched as renames from the file manifest
            for rem_np in removed:
                if rem_np in synced_files:
                    synced_files.pop(rem_np, None)
                    dirty = True

            if dirty:
                self._save_gallery(data)
            self._last_watch_sig = cur_sig
            return {"status": "synced" if dirty else "unchanged", "changes": changes}

    def update_live_camera_frame(self, image_bytes: bytes):
        """Stores a fresh camera snapshot pushed by the frontend stream."""
        if image_bytes:
            self._latest_frame_bytes = image_bytes
            self._latest_frame_ts = time.time()

    def ensure_models(self, download: bool = True) -> bool:
        """Ensures YuNet detector and SFace recognizer ONNX weights exist locally."""
        specs = [(YUNET_MODEL, YUNET_URL), (SFACE_MODEL, SFACE_URL)]
        for path, url in specs:
            if path.exists() and path.stat().st_size > 10_000:
                continue
            if not download:
                return False
            try:
                app_logger.info(f"[FaceIdentity] Downloading OpenCV Zoo model: {path.name}...")
                req = urllib.request.Request(url, headers={"User-Agent": "ADA-Vision/1.0"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = resp.read()
                if len(data) < 10_000:
                    raise RuntimeError(f"Unexpected small model download ({len(data)} bytes)")
                path.write_bytes(data)
                app_logger.info(f"[FaceIdentity] Saved {path.name} ({len(data)} bytes).")
            except Exception as e:
                app_logger.warning(f"[FaceIdentity] Model download failed for {path.name}: {e}")
                return False
        return True

    def _ensure_engines(self, width: int = 640, height: int = 480, score_threshold: float = 0.55) -> bool:
        if not self.ensure_models(download=True):
            return False
        try:
            if self._detector is None:
                self._detector = cv2.FaceDetectorYN.create(str(YUNET_MODEL), "", (width, height), score_threshold, 0.3, 10)
            else:
                self._detector.setInputSize((width, height))
                self._detector.setScoreThreshold(score_threshold)
            if self._recognizer is None:
                self._recognizer = cv2.FaceRecognizerSF.create(str(SFACE_MODEL), "")
            return True
        except Exception as e:
            app_logger.error(f"[FaceIdentity] Failed initializing OpenCV face models: {e}")
            return False

    def _load_gallery(self) -> Dict[str, Any]:
        if not self.gallery_path.exists():
            return {"people": {}}
        try:
            with open(self.gallery_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "people" in data:
                return data
        except Exception as e:
            app_logger.warning(f"[FaceIdentity] Failed reading face gallery: {e}")
        return {"people": {}}

    def _save_gallery(self, data: Dict[str, Any]):
        os.makedirs(self.gallery_path.parent, exist_ok=True)
        with open(self.gallery_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def list_enrolled(self) -> List[Dict[str, Any]]:
        """Lists all enrolled identities without raw embedding arrays."""
        self.sync_named_image_folder()
        people = self._load_gallery().get("people", {})
        out: List[Dict[str, Any]] = []
        for k, v in people.items():
            out.append({
                "key": k,
                "name": v.get("name", k),
                "role": v.get("role", "friend"),
                "honorific": v.get("honorific", ""),
                "notes": v.get("notes", ""),
                "sample_count": len(v.get("embeddings", [])),
                "updated_at": v.get("updated_at"),
            })
        return out

    def remove_person(self, name: str) -> bool:
        key = (name or "").strip().lower()
        with self._sync_lock:
            data = self._load_gallery()
            if key in data.get("people", {}):
                del data["people"][key]
                for sf_p in [np for np, info in data.get("synced_files", {}).items() if info.get("key") == key]:
                    data["synced_files"].pop(sf_p, None)
                self._save_gallery(data)
                return True
        return False

    def _decode_image(self, img_input: Union[bytes, str, np.ndarray]) -> Optional[np.ndarray]:
        if isinstance(img_input, np.ndarray):
            return img_input
        if isinstance(img_input, str):
            raw_s = img_input.strip()
            if os.path.isfile(raw_s):
                return cv2.imread(raw_s)
            if "," in raw_s and raw_s.startswith("data:image"):
                raw_s = raw_s.split(",", 1)[1]
            try:
                img_input = base64.b64decode(raw_s)
            except Exception:
                return None
        if isinstance(img_input, (bytes, bytearray)):
            arr = np.frombuffer(bytes(img_input), dtype=np.uint8)
            return cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return None

    def _enhance_low_light_frame(self, frame_bgr: np.ndarray) -> np.ndarray:
        """Applies non-destructive gamma lift + LAB CLAHE for dim room/evening webcam captures."""
        mean_luma = float(frame_bgr.mean())
        gamma = 0.42 if mean_luma < 70.0 else 0.55
        clip = 3.0 if mean_luma < 70.0 else 2.2
        lut = np.array([((i / 255.0) ** gamma) * 255.0 for i in range(256)], dtype=np.uint8)
        lifted = cv2.LUT(frame_bgr, lut)
        lab = cv2.cvtColor(lifted, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
        l_eq = clahe.apply(l_ch)
        return cv2.cvtColor(cv2.merge((l_eq, a_ch, b_ch)), cv2.COLOR_LAB2BGR)

    @staticmethod
    def _find_bright_screen_boxes(frame_bgr: np.ndarray) -> List[Tuple[int, int, int, int]]:
        """Finds isolated bright rectangular screen regions (e.g. phone display held in dim room)."""
        h, w = frame_bgr.shape[:2]
        if w < 320 or h < 240:
            return []
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        blur = cv2.GaussianBlur(gray, (15, 15), 0)
        mask = (blur > 120).astype(np.uint8)
        n_labels, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        frame_area = w * h
        boxes: List[Tuple[int, int, int, int, int]] = []
        for cid in range(1, n_labels):
            rx, ry, rw, rh, area = [int(v) for v in stats[cid]]
            if 4000 <= area <= int(frame_area * 0.72) and rw >= 50 and rh >= 50:
                pad = 18
                x1, y1 = max(0, rx - pad), max(0, ry - pad)
                x2, y2 = min(w, rx + rw + pad), min(h, ry + rh + pad)
                boxes.append((area, x1, y1, x2, y2))
        boxes.sort(reverse=True)
        return [(x1, y1, x2, y2) for _, x1, y1, x2, y2 in boxes[:2]]

    @staticmethod
    def _enhance_screen_roi(roi_bgr: np.ndarray) -> List[np.ndarray]:
        """Produces local contrast-stretched & highlight-tamed phone-screen variants."""
        p2, p99 = np.percentile(roi_bgr, (2, 99.5))
        if p99 <= p2 + 6:
            return []
        f_roi = roi_bgr.astype(np.float32)
        stretched = np.clip((f_roi - p2) * (255.0 / (p99 - p2)), 0, 255).astype(np.uint8)
        blur = cv2.GaussianBlur(stretched, (0, 0), 1.0)
        sharp_stretch = cv2.addWeighted(stretched, 1.25, blur, -0.25, 0)

        norm = np.clip(f_roi / max(1.0, float(p99)), 0.0, 1.0)
        g_dark = np.clip((norm ** 2.8) * 255.0, 0, 255).astype(np.uint8)
        g_lo, g_hi = np.percentile(g_dark, (2, 99))
        if g_hi > g_lo + 6:
            g_stretch = np.clip((g_dark.astype(np.float32) - g_lo) * (255.0 / (g_hi - g_lo)), 0, 255).astype(np.uint8)
            return [sharp_stretch, g_stretch]
        return [sharp_stretch]

    def _enhance_highlight_frame(self, frame_bgr: np.ndarray) -> np.ndarray:
        """Tames overexposed glowing phone-LCD highlights (gamma > 1 + gentle CLAHE) for YuNet detection."""
        gamma = 1.75
        lut = np.array([((i / 255.0) ** gamma) * 255.0 for i in range(256)], dtype=np.uint8)
        tamed = cv2.LUT(frame_bgr, lut)
        lab = cv2.cvtColor(tamed, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        l_eq = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8)).apply(l_ch)
        return cv2.cvtColor(cv2.merge((l_eq, a_ch, b_ch)), cv2.COLOR_LAB2BGR)

    @staticmethod
    def _bbox_overlap(box_a: np.ndarray, box_b: np.ndarray) -> Tuple[float, float]:
        ax1, ay1, aw, ah = float(box_a[0]), float(box_a[1]), float(box_a[2]), float(box_a[3])
        bx1, by1, bw, bh = float(box_b[0]), float(box_b[1]), float(box_b[2]), float(box_b[3])
        ax2, ay2 = ax1 + aw, ay1 + ah
        bx2, by2 = bx1 + bw, by1 + bh
        ix1, iy1 = max(ax1, bx1), max(ay1, by1)
        ix2, iy2 = min(ax2, bx2), min(ay2, by2)
        inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
        if inter <= 0:
            return 0.0, 0.0
        area_a = aw * ah
        area_b = bw * bh
        union = area_a + area_b - inter
        min_area = min(area_a, area_b)
        return (inter / union if union > 0 else 0.0), (inter / min_area if min_area > 0 else 0.0)

    def _merge_candidate_face(self, raw_pairs: List[Tuple[np.ndarray, np.ndarray]], face: np.ndarray, src_img: np.ndarray, prefer_replace: bool = False):
        for idx, (rf, _) in enumerate(raw_pairs):
            iou, iom = self._bbox_overlap(rf, face)
            if iou > 0.35 or iom > 0.48:
                if prefer_replace:
                    raw_pairs[idx] = (face, src_img)
                return
        raw_pairs.append((face, src_img))

    def _detect_mapped_tile(
        self,
        raw_pairs: List[Tuple[np.ndarray, np.ndarray]],
        src_img: np.ndarray,
        x_offset: int,
        y_offset: int,
        scale_back: float,
        full_src_img: np.ndarray,
        score_threshold: float,
    ):
        th, tw = src_img.shape[:2]
        if tw < 64 or th < 64:
            return
        src_img = np.ascontiguousarray(src_img)
        with self._sync_lock:
            self._detector.setInputSize((tw, th))
            self._detector.setScoreThreshold(score_threshold)
            try:
                _, dets = self._detector.detect(src_img)
            except cv2.error as e:
                app_logger.debug(f"[FaceIdentity] Skipping tile ({tw}x{th}) detect: {e}")
                return
        if dets is None or len(dets) == 0:
            return
        for d in dets:
            mapped = d.copy()
            # Remap x,y,w,h and 5 landmarks (cols 4..13) back into full_src_img coordinates
            for col in range(0, 14, 2):
                if col == 2:
                    mapped[col] = d[col] * scale_back
                else:
                    mapped[col] = d[col] * scale_back + x_offset
            for col in range(1, 14, 2):
                if col == 3:
                    mapped[col] = d[col] * scale_back
                else:
                    mapped[col] = d[col] * scale_back + y_offset
            self._merge_candidate_face(raw_pairs, mapped, full_src_img, prefer_replace=False)

    def extract_face_features(self, frame_bgr: np.ndarray) -> List[Tuple[np.ndarray, np.ndarray]]:
        """
        Detects faces in a BGR image and returns list of (face_row, 128D_feature) sorted largest-first.
        Combines raw, shadow-lifted (gamma=0.55), highlight-tamed phone-LCD (gamma=1.75), half-scale,
        and overlapping horizontal crop tiles so bright/small/close-up phone screens beside real faces
        are reliably detected.
        """
        if frame_bgr is None or frame_bgr.size == 0:
            return []
        frame_bgr = np.ascontiguousarray(frame_bgr)
        h, w = frame_bgr.shape[:2]
        with self._sync_lock:
            if not self._ensure_engines(width=w, height=h, score_threshold=0.50):
                return []

            raw_pairs: List[Tuple[np.ndarray, np.ndarray]] = []
            _, faces = self._detector.detect(frame_bgr)
            if faces is not None and len(faces) > 0:
                for face in faces:
                    raw_pairs.append((face, frame_bgr))

            # Always check shadow-lifted pass in dim rooms OR whenever <=1 face was found
            lifted = None
            if float(frame_bgr.mean()) < 110.0 or len(raw_pairs) <= 1:
                lifted = self._enhance_low_light_frame(frame_bgr)
                self._ensure_engines(width=w, height=h, score_threshold=0.40)
                _, lift_faces = self._detector.detect(lifted)
                if lift_faces is not None and len(lift_faces) > 0:
                    prefer_lifted = float(frame_bgr.mean()) < 90.0
                    for lf in lift_faces:
                        self._merge_candidate_face(raw_pairs, lf, lifted, prefer_replace=prefer_lifted)

            if w >= 480 and h >= 320:
                tamed = self._enhance_highlight_frame(frame_bgr)
                self._ensure_engines(width=w, height=h, score_threshold=0.44)
                _, hi_faces = self._detector.detect(tamed)
                if hi_faces is not None and len(hi_faces) > 0:
                    for hf in hi_faces:
                        self._merge_candidate_face(raw_pairs, hf, tamed, prefer_replace=False)

                # Half-scale scan catches close-up giant faces held near the webcam
                half_raw = cv2.resize(frame_bgr, (w // 2, h // 2))
                self._detect_mapped_tile(raw_pairs, half_raw, 0, 0, 2.0, frame_bgr, score_threshold=0.46)
                half_tamed = cv2.resize(tamed, (w // 2, h // 2))
                self._detect_mapped_tile(raw_pairs, half_tamed, 0, 0, 2.0, tamed, score_threshold=0.44)

                # Scan Left / Center / Right horizontal tiles so small blown-out phone faces beside a webcam user are rescued
                for x1, x2 in ((0, int(w * 0.58)), (int(w * 0.21), int(w * 0.79)), (int(w * 0.42), w)):
                    self._detect_mapped_tile(raw_pairs, frame_bgr[:, x1:x2], x1, 0, 1.0, frame_bgr, score_threshold=0.48)
                    self._detect_mapped_tile(raw_pairs, tamed[:, x1:x2], x1, 0, 1.0, tamed, score_threshold=0.44)
                    if lifted is not None:
                        self._detect_mapped_tile(raw_pairs, lifted[:, x1:x2], x1, 0, 1.0, lifted, score_threshold=0.48)

                # Local contrast recovery strictly inside glowing phone-screen bounding boxes in dim rooms
                if float(frame_bgr.mean()) < 115.0 and float(np.percentile(frame_bgr, 96)) >= 175.0:
                    for sx1, sy1, sx2, sy2 in self._find_bright_screen_boxes(frame_bgr):
                        raw_roi = frame_bgr[sy1:sy2, sx1:sx2]
                        rh, rw = raw_roi.shape[:2]
                        scale = 2.0 if max(rw, rh) < 520 else 1.0
                        for enh_roi in self._enhance_screen_roi(raw_roi):
                            canvas = frame_bgr.copy()
                            canvas[sy1:sy2, sx1:sx2] = enh_roi
                            det_img = (
                                cv2.resize(enh_roi, (int(rw * scale), int(rh * scale)), interpolation=cv2.INTER_CUBIC)
                                if scale != 1.0
                                else enh_roi
                            )
                            self._detect_mapped_tile(
                                raw_pairs,
                                det_img,
                                sx1,
                                sy1,
                                1.0 / scale,
                                canvas,
                                score_threshold=0.42,
                            )

            self._detector.setInputSize((w, h))
            self._detector.setScoreThreshold(0.50)

            if not raw_pairs:
                return []

            results: List[Tuple[np.ndarray, np.ndarray]] = []
            sorted_pairs = sorted(raw_pairs, key=lambda pair: float(pair[0][2] * pair[0][3]), reverse=True)
            for face, src_img in sorted_pairs:
                aligned = self._recognizer.alignCrop(src_img, face)
                feat = self._recognizer.feature(aligned)
                results.append((face, feat))
            return results

    def enroll_person(
        self,
        name: str,
        images: Sequence[Union[bytes, str, np.ndarray]],
        role: str = "friend",
        honorific: str = "",
        notes: str = "",
        replace: bool = False,
    ) -> Dict[str, Any]:
        """Enrolls one or more reference photos for a person into the offline gallery."""
        clean_name = (name or "").strip()
        if not clean_name:
            return {"status": "error", "message": "Person name is required."}

        new_embeddings: List[List[float]] = []
        skipped = 0
        for img in images:
            frame = self._decode_image(img)
            prim_vec = self._extract_primary_face_feature(frame) if frame is not None else None
            if prim_vec is None:
                skipped += 1
                continue
            vec = prim_vec.flatten().astype(float).tolist()
            new_embeddings.append(vec)

        if not new_embeddings:
            return {
                "status": "error",
                "message": f"No clear face detected across {len(images)} provided image(s).",
            }

        data = self._load_gallery()
        people = data.setdefault("people", {})
        key = clean_name.lower()
        existing = people.get(key, {})
        combined = new_embeddings if replace else (existing.get("embeddings", []) + new_embeddings)

        default_honorific = honorific.strip() or existing.get("honorific") or (
            "Boss" if role.lower() == "owner" else clean_name
        )
        people[key] = {
            "name": clean_name,
            "role": role.strip().lower(),
            "honorific": default_honorific,
            "notes": notes.strip() or existing.get("notes", ""),
            "embeddings": combined[-8:],  # keep up to 8 diverse samples
            "updated_at": time.time(),
        }
        self._save_gallery(data)

        # Link to social graph if not owner and profile syncing is enabled for this gallery
        if self.sync_profile and role.lower() != "owner":
            try:
                from backend.memory.profile_store import profile_store
                profile_store.upsert_contact(
                    clean_name,
                    alias=clean_name,
                    role=role.lower(),
                    notes=notes or f"Enrolled visual profile ({role}).",
                )
            except Exception:
                pass

        return {
            "status": "ok",
            "name": clean_name,
            "role": role.lower(),
            "honorific": default_honorific,
            "added_samples": len(new_embeddings),
            "skipped_images": skipped,
            "total_samples": len(people[key]["embeddings"]),
        }

    def enroll_from_camera(
        self,
        name: str,
        role: str = "friend",
        honorific: str = "",
        notes: str = "",
        sample_count: int = 2,
    ) -> Dict[str, Any]:
        """Captures live frames from webcam and permanently enrolls the visible person."""
        frames: List[np.ndarray] = []
        for idx in range(max(1, min(sample_count, 3))):
            frm = self.capture_webcam_frame(warmup_frames=6 if idx == 0 else 2, keep_open=False)
            if frm is not None and float(frm.mean()) >= 1.5:
                frames.append(frm)
            if idx + 1 < sample_count:
                time.sleep(0.15)

        if not frames:
            return {
                "status": "no_camera",
                "message": "I couldn't get a clear camera frame to enroll this face. Check that camera access is active and lighting is visible.",
            }

        res = self.enroll_person(name=name, images=frames, role=role, honorific=honorific, notes=notes)
        if res.get("status") != "ok":
            return res

        # Persist a clean reference JPEG in known_faces/ so filename-sync preserves it across restarts
        try:
            ref_dir = self.watch_dirs[0] if self.watch_dirs else DEFAULT_KNOWN_FACES_DIR
            os.makedirs(ref_dir, exist_ok=True)
            base_label = re.sub(r'[<>:"/\\|?*]', "", res.get("honorific") or res.get("name") or name).strip() or "person"
            if role.lower() == "owner":
                base_label = res.get("name") or "Jainam"
            candidate = ref_dir / f"{base_label}.jpg"
            suffix_idx = 2
            while candidate.exists():
                candidate = ref_dir / f"{base_label} ({suffix_idx}).jpg"
                suffix_idx += 1
            cv2.imwrite(str(candidate), frames[0])
            res["saved_photo"] = str(candidate)
        except Exception as e:
            app_logger.debug(f"[FaceIdentity] Could not save reference photo: {e}")

        return res

    def _schedule_live_cap_release_locked(self, idle_seconds: float = 8.0) -> None:
        if self._live_cap_timer is not None:
            try:
                self._live_cap_timer.cancel()
            except Exception:
                pass
            self._live_cap_timer = None
        if self._live_cap is not None:
            timer = threading.Timer(idle_seconds, self.stop_live_webcam)
            timer.daemon = True
            timer.start()
            self._live_cap_timer = timer

    def stop_live_webcam(self) -> bool:
        """Releases any persistent warm OpenCV live capture handle cleanly."""
        with self._live_cam_lock:
            if self._live_cap_timer is not None:
                try:
                    self._live_cap_timer.cancel()
                except Exception:
                    pass
                self._live_cap_timer = None
            cap = self._live_cap
            self._live_cap = None
            self._live_cap_ts = 0.0
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
                return True
            return False

    def capture_webcam_frame(
        self,
        camera_index: int = 0,
        warmup_frames: int = 10,
        keep_open: bool = False,
    ) -> Optional[np.ndarray]:
        """
        Captures webcam frame(s) cleanly across DirectShow / MediaFoundation backends, falling
        back to fresh frontend WebRTC frames when the hardware device is busy. When `keep_open`
        is True (headless Live Vision mode), keeps the hardware capture handle open between
        frames so the camera stays active with ~30ms frame reads until `stop_live_webcam()`.
        """
        self._last_capture_brackets: List[np.ndarray] = []

        # Fast-path: reuse warm persistent live webcam handle when active
        with self._live_cam_lock:
            if self._live_cap is not None and self._live_cap.isOpened():
                try:
                    self._live_cap.grab()
                    ok_live, frm_live = self._live_cap.read()
                    if ok_live and frm_live is not None and frm_live.size > 0 and float(frm_live.mean()) >= 1.0:
                        self._live_cap_ts = time.time()
                        self._schedule_live_cap_release_locked()
                        self._last_capture_brackets = [frm_live]
                        return frm_live
                except Exception:
                    pass
                try:
                    self._live_cap.release()
                except Exception:
                    pass
                self._live_cap = None

        valid_cached = None
        if self._latest_frame_bytes and (time.time() - self._latest_frame_ts) < 5.0:
            cached = self._decode_image(self._latest_frame_bytes)
            if cached is not None and float(cached.mean()) >= 3.0 and float(cached.std()) >= 1.5:
                valid_cached = cached
                # Prefer fresh non-black frontend WebRTC frames so Windows FrameServer stays shared cleanly
                sat_c = float((cached >= 220).all(axis=2).mean())
                p97_c = float(np.percentile(cached, 97))
                if keep_open or (
                    cached.shape[1] >= 960
                    and sat_c < 0.008
                    and not (float(cached.mean()) < 105.0 and p97_c >= 210.0)
                ):
                    self._last_capture_brackets = [cached]
                    return cached
            elif cached is not None:
                app_logger.info(
                    f"[FaceIdentity] Ignoring blank/black cached frame (mean={cached.mean():.1f}); using hardware webcam."
                )

        if sys.platform == "win32":
            resolved_idx = _resolve_physical_camera_index(camera_index)
            if resolved_idx is None:
                app_logger.info("[FaceIdentity] Only virtual/phone cameras detected; skipping OpenCV capture.")
                if valid_cached is not None:
                    self._last_capture_brackets = [valid_cached]
                    return valid_cached
                return None
            if resolved_idx != camera_index:
                app_logger.info(
                    f"[FaceIdentity] Remapping camera index {camera_index} -> {resolved_idx} to avoid virtual/phone camera."
                )
            camera_index = resolved_idx
            # Prefer shared MediaFoundation FrameServer cleanly; never call cap.set() so system camera quality stays untouched
            attempts = (cv2.CAP_MSMF, cv2.CAP_DSHOW, cv2.CAP_ANY)
        else:
            attempts = (cv2.CAP_ANY,)

        diag_notes: List[str] = []
        for backend_flag in attempts:
            cap = None
            try:
                cap = cv2.VideoCapture(camera_index, backend_flag)
                if not cap or not cap.isOpened():
                    diag_notes.append(f"flag={backend_flag}:not_opened")
                    continue

                best_frame = None
                best_brightness = -1.0
                black_frames = 0
                consecutive_fails = 0
                for _ in range(max(1, warmup_frames)):
                    try:
                        ok, frm = cap.read()
                    except Exception:
                        ok, frm = False, None
                    if ok and frm is not None and frm.size > 0:
                        consecutive_fails = 0
                        b = float(frm.mean())
                        if b < 0.8:
                            black_frames += 1
                            continue
                        if best_frame is None or b >= best_brightness:
                            best_frame = frm
                            best_brightness = b
                    else:
                        consecutive_fails += 1
                        if best_frame is None and consecutive_fails >= 4:
                            break
                    time.sleep(0.04)

                if best_frame is None:
                    reason = "black_frames" if black_frames > 0 else "no_frames"
                    diag_notes.append(f"flag={backend_flag}:{reason}")
                    continue

                self._last_capture_brackets = [best_frame]
                if keep_open:
                    with self._live_cam_lock:
                        if self._live_cap is not None and self._live_cap is not cap:
                            try:
                                self._live_cap.release()
                            except Exception:
                                pass
                        self._live_cap = cap
                        self._live_cap_ts = time.time()
                        self._schedule_live_cap_release_locked()
                        cap = None
                        cap = None
                return best_frame
            except Exception as e:
                diag_notes.append(f"flag={backend_flag}:err={e}")
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

        if valid_cached is not None:
            app_logger.info(
                f"[FaceIdentity] Hardware webcam busy ({', '.join(diag_notes)}); using fresh frontend camera frame."
            )
            self._last_capture_brackets = [valid_cached]
            return valid_cached

        app_logger.warning(f"[FaceIdentity] All webcam backends failed ({', '.join(diag_notes)}).")
        return None

    def _auxiliary_face_features(self, frame_bgr: np.ndarray, face_row: np.ndarray) -> List[np.ndarray]:
        """
        Extracts horizontally mirrored and contrast-stretched/sharpened features for a face ROI
        to handle webcam mirroring and glowing phone LCD screens in dim lighting.
        """
        aux: List[np.ndarray] = []
        if self._detector is None or not hasattr(self._recognizer, "alignCrop"):
            return aux
        try:
            x, y, w, h = [int(round(float(v))) for v in face_row[:4]]
            ih, iw = frame_bgr.shape[:2]
            if w < 12 or h < 12:
                return aux
            pad_w, pad_h = int(w * 0.55), int(h * 0.55)
            x1, y1 = max(0, x - pad_w), max(0, y - pad_h)
            x2, y2 = min(iw, x + w + pad_w), min(ih, y + h + pad_h)
            roi = frame_bgr[y1:y2, x1:x2]
            if roi.size == 0:
                return aux

            rh, rw = roi.shape[:2]
            variants = [cv2.flip(roi, 1)]
            # Contrast-stretched + sharpened variant removes LCD backlight washout
            lo, hi = np.percentile(roi, (2, 98))
            stretched = (
                np.clip((roi.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
                if hi > lo + 12
                else roi.copy()
            )
            blur = cv2.GaussianBlur(stretched, (0, 0), 1.0)
            sharp = cv2.addWeighted(stretched, 1.30, blur, -0.30, 0)
            variants.append(sharp)
            variants.append(cv2.flip(sharp, 1))

            with self._sync_lock:
                self._detector.setInputSize((rw, rh))
                self._detector.setScoreThreshold(0.40)
                for v_img in variants:
                    v_c = np.ascontiguousarray(v_img)
                    _, dets = self._detector.detect(v_c)
                    if dets is not None and len(dets) > 0:
                        largest = max(dets, key=lambda r: float(r[2] * r[3]))
                        al = self._recognizer.alignCrop(v_c, largest)
                        aux.append(self._recognizer.feature(al))
        except Exception as e:
            app_logger.debug(f"[FaceIdentity] Auxiliary ROI extract skipped: {e}")
        return aux

    def _match_frame_once(
        self,
        frame_bgr: np.ndarray,
        gallery: Dict[str, Any],
        score_threshold: float,
    ) -> Dict[str, Any]:
        """Runs detection and gallery matching once on a single frame orientation."""
        detected = self.extract_face_features(frame_bgr)
        if not detected:
            return {
                "status": "no_faces",
                "recognized": [],
                "detections": [],
                "unknown_count": 0,
                "total_faces": 0,
                "mean_brightness": round(float(frame_bgr.mean()), 1),
                "debug_scores": [],
                "annotated": None,
            }

        recognized_by_key: Dict[str, Dict[str, Any]] = {}
        matched_det_by_key: Dict[str, Dict[str, Any]] = {}
        unknown_dets: List[Dict[str, Any]] = []
        unknown_count = 0
        debug_scores: List[Dict[str, Any]] = []
        dbg_img: Optional[np.ndarray] = None

        for face_row, feat in detected:
            person_scores: Dict[str, float] = {}
            for key, person in gallery.items():
                best_for_person = -1.0
                for emb in person.get("embeddings", []):
                    ref_vec = np.asarray(emb, dtype=np.float32).reshape(1, -1)
                    score = float(self._recognizer.match(feat, ref_vec, cv2.FaceRecognizerSF_FR_COSINE))
                    if score > best_for_person:
                        best_for_person = score
                person_scores[key] = best_for_person

            best_key = max(person_scores, key=person_scores.get) if person_scores else None
            best_score = person_scores[best_key] if best_key else -1.0

            det_conf = float(face_row[-1]) if isinstance(face_row, np.ndarray) and face_row.size >= 15 else 1.0
            used_aux = False
            # If borderline/glare/mirrored webcam view misses primary threshold, inspect auxiliary views
            if best_score < score_threshold and det_conf >= 0.65 and self._detector is not None and isinstance(face_row, np.ndarray) and face_row.size >= 4:
                for aux_feat in self._auxiliary_face_features(frame_bgr, face_row):
                    for key, person in gallery.items():
                        for emb in person.get("embeddings", []):
                            ref_vec = np.asarray(emb, dtype=np.float32).reshape(1, -1)
                            s_aux = float(self._recognizer.match(aux_feat, ref_vec, cv2.FaceRecognizerSF_FR_COSINE))
                            if s_aux > person_scores[key]:
                                person_scores[key] = s_aux
                new_best_key = max(person_scores, key=person_scores.get) if person_scores else None
                new_best_score = person_scores[new_best_key] if new_best_key else -1.0
                if new_best_score > best_score:
                    used_aux = True
                    best_key = new_best_key
                    best_score = new_best_score

            sorted_vals = sorted(person_scores.values(), reverse=True)
            second_score = sorted_vals[1] if len(sorted_vals) > 1 else -1.0
            strict_margin = score_threshold >= 0.42
            if used_aux or strict_margin:
                matched_ok = best_key is not None and (
                    (best_score >= max(score_threshold, 0.42) and (len(sorted_vals) == 1 or (best_score - second_score) >= 0.10))
                    or best_score >= 0.50
                )
            else:
                margin_ok = best_score >= 0.30 and (len(sorted_vals) == 1 or (best_score - second_score) >= 0.08)
                matched_ok = best_key is not None and (best_score >= score_threshold or margin_ok)

            debug_scores.append({
                **{k: round(v, 3) for k, v in person_scores.items()},
                "det": round(det_conf, 2),
            })

            bbox_list = (
                [int(round(float(v))) for v in face_row[:4]]
                if isinstance(face_row, np.ndarray) and face_row.size >= 4
                else [0, 0, 0, 0]
            )
            matched_label = None
            if matched_ok:
                p = gallery[best_key]
                conf_r = round(best_score, 3)
                matched_label = f"{p.get('name', best_key)} ({best_score:.2f})"
                prev = recognized_by_key.get(best_key)
                if prev is None or best_score > prev["confidence"]:
                    info = {
                        "key": best_key,
                        "name": p.get("name", best_key),
                        "role": p.get("role", "friend"),
                        "honorific": p.get("honorific", p.get("name", best_key)),
                        "notes": p.get("notes", ""),
                        "confidence": conf_r,
                    }
                    recognized_by_key[best_key] = info
                    matched_det_by_key[best_key] = {**info, "bbox": bbox_list, "matched": True}
            elif det_conf >= 0.55:
                unknown_count += 1
                matched_label = f"unknown ({best_score:.2f})"
                unknown_dets.append({
                    "key": None,
                    "name": "Unknown",
                    "honorific": "Unknown",
                    "role": "unknown",
                    "confidence": round(best_score, 3),
                    "bbox": bbox_list,
                    "matched": False,
                })

            # Annotate snapshot copy for live troubleshooting (saved below in logs/ when sync_profile=True)
            if self.sync_profile and isinstance(face_row, np.ndarray) and face_row.size >= 4 and frame_bgr.shape[0] >= 120:
                if dbg_img is None:
                    dbg_img = frame_bgr.copy()
                bx, by, bw, bh = bbox_list
                color = (0, 255, 128) if matched_ok else (0, 140, 255)
                cv2.rectangle(dbg_img, (bx, by), (bx + bw, by + bh), color, 2)
                if matched_label:
                    cv2.putText(dbg_img, matched_label, (bx, max(18, by - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)

        recognized = sorted(recognized_by_key.values(), key=lambda x: x["confidence"], reverse=True)
        detections = sorted(matched_det_by_key.values(), key=lambda x: x["confidence"], reverse=True) + unknown_dets
        return {
            "status": "ok",
            "recognized": recognized,
            "detections": detections,
            "unknown_count": unknown_count,
            "total_faces": len(detected),
            "mean_brightness": round(float(frame_bgr.mean()), 1),
            "debug_scores": debug_scores,
            "annotated": dbg_img,
        }

    def _scan_rotated_screen_rois(
        self,
        frames: Sequence[np.ndarray],
        gallery: Dict[str, Any],
        score_threshold: float,
        merged_by_key: Dict[str, Dict[str, Any]],
        merged_dets_by_key: Dict[str, Dict[str, Any]],
    ) -> int:
        """Checks 90-degree rotated glowing phone-screen ROIs inside upright frames."""
        extra_total = 0
        for s_frame in frames:
            for sx1, sy1, sx2, sy2 in self._find_bright_screen_boxes(s_frame):
                raw_roi = s_frame[sy1:sy2, sx1:sx2]
                for enh_roi in self._enhance_screen_roi(raw_roi)[:1]:
                    eh, ew = enh_roi.shape[:2]
                    up_roi = cv2.resize(enh_roi, (ew * 2, eh * 2), interpolation=cv2.INTER_CUBIC) if max(ew, eh) < 520 else enh_roi
                    roi_bbox = [int(sx1), int(sy1), int(sx2 - sx1), int(sy2 - sy1)]
                    for rot_code in (cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_90_CLOCKWISE):
                        r_roi = cv2.rotate(up_roi, rot_code)
                        r_res = self._match_frame_once(r_roi, gallery, score_threshold)
                        for p in r_res.get("recognized", []):
                            prev = merged_by_key.get(p["key"])
                            if prev is None or p["confidence"] > prev["confidence"]:
                                merged_by_key[p["key"]] = p
                                merged_dets_by_key[p["key"]] = {**p, "bbox": roi_bbox, "matched": True}
                            extra_total = max(extra_total, len(merged_by_key))
        return extra_total

    def identify_faces(
        self,
        frame_bgr: Optional[np.ndarray] = None,
        image_input: Optional[Union[bytes, str]] = None,
        score_threshold: float = COSINE_THRESHOLD,
        allow_rotation: bool = True,
    ) -> Dict[str, Any]:
        """Detects and identifies all visible faces against the enrolled gallery."""
        from_live_webcam = False
        extra_brackets: List[np.ndarray] = []
        if frame_bgr is None and image_input is not None:
            frame_bgr = self._decode_image(image_input)
        if frame_bgr is None:
            from_live_webcam = True
            if not allow_rotation:
                frame_bgr = self.capture_webcam_frame(warmup_frames=5, keep_open=True)
            else:
                frame_bgr = self.capture_webcam_frame()
            brackets = list(getattr(self, "_last_capture_brackets", []))
            if len(brackets) > 1:
                extra_brackets = brackets[1:]

        if frame_bgr is None:
            return {
                "status": "no_camera",
                "recognized": [],
                "detections": [],
                "frame_size": [0, 0],
                "unknown_count": 0,
                "total_faces": 0,
                "greeting": build_person_greeting([], 0),
            }

        self.sync_named_image_folder()
        gallery = self._load_gallery().get("people", {})
        if not gallery:
            return {
                "status": "empty_gallery",
                "recognized": [],
                "detections": [],
                "frame_size": [int(frame_bgr.shape[1]), int(frame_bgr.shape[0])],
                "unknown_count": 0,
                "total_faces": 0,
                "greeting": build_person_greeting([], 0),
            }

        # Ambient dim-room guard: tighten match threshold in continuous live mode when scene has no bright phone highlight
        effective_threshold = score_threshold
        if not allow_rotation:
            try:
                ambient_mean = float(frame_bgr.mean())
                ambient_p97 = float(np.percentile(frame_bgr, 97))
                if ambient_mean < 16.5 and ambient_p97 < 190.0:
                    effective_threshold = max(score_threshold, 0.44)
            except Exception:
                pass

        best_res = self._match_frame_once(frame_bgr, gallery, effective_threshold)
        best_frame = frame_bgr
        best_rot = "0deg"

        # Auto-recover sideways / rotated uploaded photos (skip full-frame 90/180 on live video streams)
        needs_rotation = allow_rotation and (not from_live_webcam) and (
            best_res["status"] == "no_faces"
            or not best_res["recognized"]
            or best_res["unknown_count"] > 0
            or best_res["total_faces"] > len(best_res["recognized"])
            or max(p["confidence"] for p in best_res["recognized"]) < 0.48
        )
        if needs_rotation and min(frame_bgr.shape[:2]) >= 64:
            def _rank(res: Dict[str, Any], rot_label: str) -> Tuple[int, int, int, int, float]:
                recs = res.get("recognized", [])
                return (
                    1 if (res.get("status") == "ok" and (len(recs) > 0 or res.get("unknown_count", 0) > 0)) else 0,
                    len(recs),
                    1 if rot_label == "0deg" else 0,
                    res.get("total_faces", 0),
                    sum(p.get("confidence", 0.0) for p in recs),
                )

            for rot_label, rot_code in (
                ("90ccw", cv2.ROTATE_90_COUNTERCLOCKWISE),
                ("90cw", cv2.ROTATE_90_CLOCKWISE),
                ("180", cv2.ROTATE_180),
            ):
                rot_frame = cv2.rotate(frame_bgr, rot_code)
                cand = self._match_frame_once(rot_frame, gallery, score_threshold)
                if _rank(cand, rot_label) > _rank(best_res, best_rot):
                    best_res = cand
                    best_frame = rot_frame
                    best_rot = rot_label
                if cand["recognized"] and cand["unknown_count"] == 0 and len(cand["recognized"]) >= len(best_res["recognized"]):
                    break

        # Merge low-exposure HDR brackets & rotated phone-screen ROIs cleanly
        merged_by_key: Dict[str, Dict[str, Any]] = {
            p["key"]: dict(p) for p in best_res.get("recognized", [])
        }
        merged_dets_by_key: Dict[str, Dict[str, Any]] = {
            d["key"]: dict(d) for d in best_res.get("detections", []) if d.get("matched") and d.get("key")
        }
        unknown_dets: List[Dict[str, Any]] = [
            dict(d) for d in best_res.get("detections", []) if not d.get("matched")
        ]
        bracket_debug_scores = list(best_res.get("debug_scores", []))
        bracket_total_faces = int(best_res.get("total_faces", 0))
        bracket_unknown = int(best_res.get("unknown_count", 0))

        if from_live_webcam:
            for b_idx, b_frame in enumerate(extra_brackets):
                b_res = self._match_frame_once(b_frame, gallery, score_threshold)
                for p in b_res.get("recognized", []):
                    prev = merged_by_key.get(p["key"])
                    if prev is None or p["confidence"] > prev["confidence"]:
                        merged_by_key[p["key"]] = p
                for d in b_res.get("detections", []):
                    if d.get("matched") and d.get("key"):
                        prev_d = merged_dets_by_key.get(d["key"])
                        if prev_d is None or d["confidence"] > prev_d["confidence"]:
                            merged_dets_by_key[d["key"]] = d
                if b_res.get("recognized"):
                    app_logger.info(
                        f"[FaceIdentity] HDR bracket #{b_idx + 1} (mean={b_frame.mean():.1f}) recognized={[p['key'] for p in b_res['recognized']]} scores={b_res['debug_scores']}"
                    )
                    if best_res["status"] == "no_faces" or not best_res["recognized"]:
                        best_frame = b_frame
                        best_res["annotated"] = b_res.get("annotated")
                    bracket_total_faces = max(bracket_total_faces, len(merged_by_key), int(b_res.get("total_faces", 0)))

            extra_roi_total = self._scan_rotated_screen_rois(
                [frame_bgr] + extra_brackets, gallery, score_threshold, merged_by_key, merged_dets_by_key
            )
            bracket_total_faces = max(bracket_total_faces, extra_roi_total)
        elif (not allow_rotation) and (not merged_by_key or bracket_unknown > 0):
            # Fast live WebRTC mode: still recover sideways phone screens without full-frame 90/180 passes
            extra_roi_total = self._scan_rotated_screen_rois(
                [frame_bgr], gallery, score_threshold, merged_by_key, merged_dets_by_key
            )
            bracket_total_faces = max(bracket_total_faces, extra_roi_total)

        recognized = sorted(merged_by_key.values(), key=lambda x: x["confidence"], reverse=True)
        unknown_count = 0 if (recognized and len(extra_brackets) > 0 and len(recognized) >= bracket_total_faces) else (
            0 if recognized and len(recognized) > len(best_res.get("recognized", [])) and bracket_unknown <= (len(recognized) - len(best_res.get("recognized", [])))
            else max(0, bracket_unknown - max(0, len(recognized) - len(best_res.get("recognized", []))))
        )
        all_detections = sorted(merged_dets_by_key.values(), key=lambda x: x["confidence"], reverse=True) + (
            unknown_dets[:unknown_count] if unknown_count > 0 else []
        )
        frame_size = [int(best_frame.shape[1]), int(best_frame.shape[0])]

        if self.sync_profile and best_frame.shape[0] >= 120:
            try:
                dbg_path = VISION_DIR.parent.parent / "logs" / "last_vision_check.jpg"
                os.makedirs(dbg_path.parent, exist_ok=True)
                out_img = best_res["annotated"] if best_res["annotated"] is not None else best_frame.copy()
                cv2.putText(
                    out_img,
                    f"mean={best_frame.mean():.1f} det={bracket_total_faces} rot={best_rot}",
                    (12, 26),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 255),
                    2,
                )
                cv2.imwrite(str(dbg_path), out_img)
            except Exception:
                pass

        if not recognized and bracket_total_faces == 0:
            app_logger.info(
                f"[FaceIdentity] No faces detected in {frame_bgr.shape[1]}x{frame_bgr.shape[0]} frame (mean={frame_bgr.mean():.1f}, brackets={len(extra_brackets)})."
            )
            return {
                "status": "no_faces",
                "recognized": [],
                "detections": [],
                "frame_size": frame_size,
                "unknown_count": 0,
                "total_faces": 0,
                "mean_brightness": best_res["mean_brightness"],
                "greeting": build_person_greeting([], 0),
            }

        app_logger.info(
            f"[FaceIdentity] {best_frame.shape[1]}x{best_frame.shape[0]} rot={best_rot} mean={best_frame.mean():.1f} "
            f"detected={bracket_total_faces} recognized={[p['key'] for p in recognized]} scores={bracket_debug_scores}"
        )

        greeting = build_person_greeting(recognized, unknown_count=unknown_count)
        return {
            "status": "ok",
            "recognized": recognized,
            "detections": all_detections,
            "frame_size": frame_size,
            "unknown_count": unknown_count,
            "total_faces": bracket_total_faces,
            "greeting": greeting,
        }


face_identity = FaceIdentityEngine()
