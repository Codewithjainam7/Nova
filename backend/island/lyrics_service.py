"""Free, cached synced lyrics service for ADA Dynamic Island (powered by lrclib.net).

Handles Spotify, YouTube, Brave/Chrome, and local media tracks by cleaning noisy
titles, parsing timestamped LRC lines, falling back to fuzzy search and plain lyrics,
and caching results locally in ~/.ada/lyrics_cache.json.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.core.logger import app_logger


DEFAULT_CACHE_PATH = Path.home() / ".ada" / "lyrics_cache.json"
_USER_AGENT = "ADA-DynamicIsland/1.0 (https://localhost)"
_HIT_TTL_SEC = 30 * 86400
_MISS_TTL_SEC = 600

_NOISE_PATTERNS = (
    r"\s*[\(\[][^)\]]*(?:official|music\s*video|lyric|lyrics|audio|visualizer|mv|hd|4k|8k|remaster|remastered|live|acoustic|slowed|reverb|bass\s*boost|full\s*song|full\s*video|video\s*song|feat\.?|ft\.?|prod\.?)[^)\]]*[\)\]]",
    r"\s*\|\s*.*$",
    r"\s*-\s*(?:remastered|remaster|radio\s*edit|single\s*version|album\s*version|bonus\s*track|explicit|clean).*$",
    r"\s*\(?\b(?:feat|ft)\.?\s+[^()|]+$",
)

_LRC_TS_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?\]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_GENERIC_ARTISTS = {"unknown artist", "unknown", "various artists", "media player", "youtube", "spotify"}

# Zero-dependency Devanagari -> Romanized Hinglish transliterator
_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo",
    "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
}
_DEV_MATRAS = {
    "ा": "a", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
}
_DEV_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v",
    "श": "sh", "ष": "sh", "स": "s", "ह": "h",
    "ळ": "l", "क्ष": "ksh", "त्र": "tr", "ज्ञ": "gy",
}
_DEV_NUKTA_MAP = {
    "क": "q", "ख": "kh", "ग": "gh", "ज": "z", "ड": "r", "ढ": "rh", "फ": "f",
}
_DEV_VIRAMA = "\u094D"
_DEV_NUKTA = "\u093C"
_DEV_ANUSVARA = "\u0902"
_DEV_CHANDRA = "\u0901"
_DEV_VISARGA = "\u0903"


def has_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI_RE.search(text or ""))


def _transliterate_devanagari_word(word: str) -> str:
    out: List[str] = []
    n = len(word)
    i = 0
    while i < n:
        ch = word[i]
        if ch in _DEV_VOWELS:
            out.append(_DEV_VOWELS[ch])
            i += 1
            continue
        if ch in _DEV_CONSONANTS:
            base = _DEV_CONSONANTS[ch]
            if i + 1 < n and word[i + 1] == _DEV_NUKTA:
                base = _DEV_NUKTA_MAP.get(ch, base)
                i += 1
            nxt = word[i + 1] if i + 1 < n else ""
            if nxt == _DEV_VIRAMA:
                out.append(base)
                i += 2
                continue
            if nxt in _DEV_MATRAS:
                out.append(base + _DEV_MATRAS[nxt])
                i += 2
                continue
            # Smart Hindi schwa deletion at word end (keep 'a' on single-consonant words like 'na')
            if i == n - 1 and len(out) >= 1:
                out.append(base)
            elif i + 1 < n and nxt in (_DEV_ANUSVARA, _DEV_CHANDRA):
                out.append(base + "a")
            elif i + 1 == n:
                out.append(base + "a")
            else:
                out.append(base + "a")
            i += 1
            continue
        if ch in (_DEV_ANUSVARA, _DEV_CHANDRA):
            out.append("n")
            i += 1
            continue
        if ch == _DEV_VISARGA:
            out.append("h")
            i += 1
            continue
        if ch in _DEV_MATRAS:
            out.append(_DEV_MATRAS[ch])
            i += 1
            continue
        if ch in ("।", "॥"):
            i += 1
            continue
        if ch != _DEV_VIRAMA and ch != _DEV_NUKTA:
            out.append(ch)
        i += 1
    res = "".join(out)
    # Polish common endings for natural Hinglish readability
    res = re.sub(r"aen$", "ein", res)
    return res


def devanagari_to_hinglish(text: str) -> str:
    """Converts Devanagari Hindi lyric lines into readable Romanized Hinglish."""
    if not has_devanagari(text):
        return text or ""
    parts = re.split(r"([\u0900-\u097F]+)", text)
    return "".join(_transliterate_devanagari_word(p) if has_devanagari(p) else p for p in parts)


def attach_romanized_lyrics(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Non-destructively enriches a lyrics payload with Romanized Hindi fields when Devanagari is present."""
    if not isinstance(payload, dict):
        return payload
    lines = payload.get("lines") or []
    plain = payload.get("plain_lines") or []
    found_dev = any(has_devanagari(str(it.get("text", ""))) for it in lines if isinstance(it, dict)) or any(
        has_devanagari(str(ln)) for ln in plain
    )
    enriched = dict(payload)
    enriched["has_devanagari"] = found_dev
    if found_dev:
        enriched["roman_lines"] = [
            {"time": it.get("time", 0), "text": devanagari_to_hinglish(str(it.get("text", "")))}
            for it in lines
            if isinstance(it, dict)
        ]
        enriched["roman_plain_lines"] = [devanagari_to_hinglish(str(ln)) for ln in plain]
    else:
        enriched["roman_lines"] = []
        enriched["roman_plain_lines"] = []
    return enriched


def clean_track_query(title: str, artist: str) -> Tuple[str, str]:
    """Normalizes noisy YouTube/Spotify titles into clean (track, artist) lookup terms."""
    t = (title or "").strip()
    a = (artist or "").strip()

    # Strip YouTube / browser suffixes
    t = re.sub(r"\s*-\s*youtube\s*$", "", t, flags=re.IGNORECASE)
    a = re.sub(r"\s*-\s*topic\s*$", "", a, flags=re.IGNORECASE)
    a = re.sub(r"\s*vevo\s*$", "", a, flags=re.IGNORECASE)

    if a.lower() in _GENERIC_ARTISTS:
        a = ""

    # If title contains "Artist - Song" and artist is missing/generic or looks like a channel, split it
    if " - " in t and not a:
        parts = [p.strip() for p in t.split(" - ", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            a, t = parts[0], parts[1]

    # Strip parenthetical/bracket noise tags
    for pat in _NOISE_PATTERNS:
        t = re.sub(pat, "", t, flags=re.IGNORECASE)

    t = re.sub(r"\s+", " ", t).strip(" -–—|")
    # Use primary artist when comma-separated (improves exact match rate)
    if "," in a:
        primary = a.split(",", 1)[0].strip()
        if primary:
            a = primary
    a = re.sub(r"\s+", " ", a).strip(" -–—|")
    return t or (title or "").strip(), a


def parse_lrc(lrc_text: str) -> List[Dict[str, Any]]:
    """Parses LRC timestamped lyrics into sorted [{time, text}] entries."""
    lines: List[Dict[str, Any]] = []
    if not lrc_text:
        return lines
    for raw in lrc_text.splitlines():
        matches = list(_LRC_TS_RE.finditer(raw))
        if not matches:
            continue
        lyric = _LRC_TS_RE.sub("", raw).strip()
        if not lyric:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_str = m.group(3) or "0"
            frac = int(frac_str) / (10 ** len(frac_str))
            lines.append({"time": round(mins * 60 + secs + frac, 2), "text": lyric})
    lines.sort(key=lambda x: x["time"])
    return lines


def _http_get_json(url: str, timeout: float = 6.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _score_candidate(item: Dict[str, Any], clean_title: str, clean_artist: str, duration: float) -> float:
    score = 0.0
    if item.get("syncedLyrics"):
        score += 50.0
    elif item.get("plainLyrics"):
        score += 20.0
    elif item.get("instrumental"):
        score += 10.0

    ct = (item.get("trackName") or "").lower().strip()
    ca = (item.get("artistName") or "").lower().strip()
    wt = clean_title.lower().strip()
    wa = clean_artist.lower().strip()

    if ct == wt:
        score += 35.0
    elif wt and wt in ct:
        score += 18.0
    if wa:
        if ca == wa:
            score += 25.0
        elif wa in ca or ca in wa:
            score += 14.0

    cand_dur = item.get("duration")
    if duration > 0 and isinstance(cand_dur, (int, float)) and cand_dur > 0:
        diff = abs(float(cand_dur) - duration)
        if diff <= 3.0:
            score += 20.0
        elif diff <= 8.0:
            score += 10.0
        elif diff > 25.0:
            score -= 15.0
    return score


def _normalize_payload(item: Dict[str, Any], source: str) -> Dict[str, Any]:
    synced_raw = item.get("syncedLyrics") or ""
    plain_raw = item.get("plainLyrics") or ""
    instrumental = bool(item.get("instrumental"))
    synced_lines = parse_lrc(synced_raw)
    plain_lines = [ln.strip() for ln in plain_raw.splitlines() if ln.strip()]
    return {
        "found": bool(synced_lines or plain_lines or instrumental),
        "synced": bool(synced_lines),
        "instrumental": instrumental,
        "source": source,
        "track_name": item.get("trackName") or "",
        "artist_name": item.get("artistName") or "",
        "lines": synced_lines,
        "plain_lines": plain_lines,
    }


class LyricsService:
    """Thread-safe, locally cached lyrics fetcher for all playing songs."""

    def __init__(self, cache_path: Optional[Path] = None):
        self.cache_path = Path(cache_path or DEFAULT_CACHE_PATH)
        self._lock = threading.Lock()
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._loaded = False

    def _load_cache(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self.cache_path.exists():
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cache = data
            except Exception:
                self._cache = {}

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            # Keep cache compact (latest 300 entries)
            if len(self._cache) > 300:
                items = sorted(self._cache.items(), key=lambda kv: kv[1].get("cached_at", 0), reverse=True)[:300]
                self._cache = dict(items)
            self.cache_path.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _fetch_from_lrclib(self, clean_title: str, clean_artist: str, duration: float) -> Dict[str, Any]:
        # 1. Exact /api/get when artist is known
        if clean_artist:
            params: Dict[str, Any] = {"track_name": clean_title, "artist_name": clean_artist}
            if duration > 10:
                params["duration"] = int(round(duration))
            url = f"https://lrclib.net/api/get?{urllib.parse.urlencode(params)}"
            try:
                data = _http_get_json(url, timeout=6.0)
                if isinstance(data, dict) and (data.get("syncedLyrics") or data.get("plainLyrics") or data.get("instrumental")):
                    norm = _normalize_payload(data, "lrclib_get")
                    if norm["synced"]:
                        return norm
                    exact_plain = norm
                else:
                    exact_plain = None
            except Exception:
                exact_plain = None
        else:
            exact_plain = None

        # 2. Filtered search (prefer syncedLyrics!)
        if clean_artist:
            s_params = urllib.parse.urlencode({"track_name": clean_title, "artist_name": clean_artist})
            try:
                items = _http_get_json(f"https://lrclib.net/api/search?{s_params}", timeout=6.0)
                if isinstance(items, list) and items:
                    best = max(items, key=lambda it: _score_candidate(it, clean_title, clean_artist, duration))
                    norm = _normalize_payload(best, "lrclib_search")
                    if norm["found"] and (norm["synced"] or exact_plain is None):
                        return norm
            except Exception:
                pass

        # 3. Broad q= search fallback (great for Hindi / YouTube / remix / collab variations)
        q_str = f"{clean_title} {clean_artist}".strip()
        try:
            items = _http_get_json(f"https://lrclib.net/api/search?{urllib.parse.urlencode({'q': q_str})}", timeout=6.0)
            if isinstance(items, list) and items:
                best = max(items, key=lambda it: _score_candidate(it, clean_title, clean_artist, duration))
                norm = _normalize_payload(best, "lrclib_q")
                if norm["found"] and (norm["synced"] or exact_plain is None):
                    return norm
        except Exception as e:
            app_logger.debug(f"[LyricsService] Search notice for '{q_str}': {e}")

        # 4. Title-only lrclib search (catches Bollywood/soundtrack tracks credited to composer/channel instead of singer)
        try:
            items = _http_get_json(f"https://lrclib.net/api/search?{urllib.parse.urlencode({'track_name': clean_title})}", timeout=6.0)
            if isinstance(items, list) and items:
                wt = clean_title.lower().strip()
                qualified = []
                for it in items:
                    ct = (it.get("trackName") or "").lower().strip()
                    if not (ct == wt or ct.startswith(wt)):
                        continue
                    cdur = it.get("duration")
                    if duration > 10 and isinstance(cdur, (int, float)) and cdur > 0:
                        if abs(float(cdur) - duration) > 12.0:
                            continue
                    qualified.append(it)
                if qualified:
                    best = max(qualified, key=lambda it: _score_candidate(it, clean_title, clean_artist, duration))
                    norm = _normalize_payload(best, "lrclib_title")
                    if norm["found"] and (norm["synced"] or exact_plain is None):
                        return norm
        except Exception as e:
            app_logger.debug(f"[LyricsService] Title-only search notice for '{clean_title}': {e}")

        if exact_plain is not None:
            return exact_plain

        # 5. Free plain-lyrics fallback via api.lyrics.ovh (excellent Bollywood & regional coverage)
        if clean_artist:
            try:
                ovh_url = (
                    f"https://api.lyrics.ovh/v1/"
                    f"{urllib.parse.quote(clean_artist)}/{urllib.parse.quote(clean_title)}"
                )
                ovh = _http_get_json(ovh_url, timeout=6.0)
                raw_lyrics = (ovh.get("lyrics") or "").strip() if isinstance(ovh, dict) else ""
                plain_lines = [ln.strip() for ln in raw_lyrics.splitlines() if ln.strip()]
                if plain_lines:
                    return {
                        "found": True,
                        "synced": False,
                        "instrumental": False,
                        "source": "lyrics_ovh",
                        "track_name": clean_title,
                        "artist_name": clean_artist,
                        "lines": [],
                        "plain_lines": plain_lines,
                    }
            except Exception as e:
                app_logger.debug(f"[LyricsService] lyrics.ovh fallback notice: {e}")

        return {
            "found": False,
            "synced": False,
            "instrumental": False,
            "source": "none",
            "track_name": clean_title,
            "artist_name": clean_artist,
            "lines": [],
            "plain_lines": [],
        }

    def get_lyrics(self, title: str, artist: str = "", duration: float = 0.0) -> Dict[str, Any]:
        clean_title, clean_artist = clean_track_query(title, artist)
        if not clean_title:
            return {"found": False, "synced": False, "instrumental": False, "lines": [], "plain_lines": []}

        cache_key = f"{clean_title.lower()}::{clean_artist.lower()}"
        now = time.time()

        with self._lock:
            self._load_cache()
            cached = self._cache.get(cache_key)
            if cached:
                ttl = _HIT_TTL_SEC if cached.get("found") else _MISS_TTL_SEC
                if (now - float(cached.get("cached_at", 0))) < ttl:
                    return attach_romanized_lyrics({k: v for k, v in cached.items() if k != "cached_at"})

        result = self._fetch_from_lrclib(clean_title, clean_artist, float(duration or 0.0))

        with self._lock:
            self._cache[cache_key] = {**result, "cached_at": now}
            self._save_cache()

        return attach_romanized_lyrics(result)


lyrics_service = LyricsService()
