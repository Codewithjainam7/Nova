import asyncio
import hashlib
import math
import os
import re
import time
from collections import OrderedDict
from typing import Dict, List, Optional

from backend.core.logger import app_logger

EMBEDDING_DIM = 384
_TOKEN_RE = re.compile(r"[a-z0-9]+")

_st_model = None
_st_checked = False


def _try_load_local_sentence_transformer():
    global _st_model, _st_checked
    if _st_checked:
        return _st_model
    _st_checked = True
    try:
        os.environ["HF_HUB_OFFLINE"] = "1"
        from sentence_transformers import SentenceTransformer
        _st_model = SentenceTransformer("all-MiniLM-L6-v2", local_files_only=True)
    except Exception:
        _st_model = None
    return _st_model


def feature_hash_embedding(text: str, dim: int = EMBEDDING_DIM) -> List[float]:
    """
    Deterministic L2-normalized word + character trigram feature projection (384-d).
    Preserves meaningful lexical/topic cosine similarity even when offline with no local ML model.
    """
    vec = [0.0] * dim
    norm_text = (text or "").lower().strip()
    if not norm_text:
        return vec

    tokens = _TOKEN_RE.findall(norm_text)
    features: List[tuple] = []
    for tok in tokens:
        features.append((f"w:{tok}", 2.0))
        padded = f"<{tok}>"
        for i in range(max(0, len(padded) - 2)):
            features.append((f"c:{padded[i:i+3]}", 1.0))
    for i in range(len(tokens) - 1):
        features.append((f"b:{tokens[i]}_{tokens[i+1]}", 1.5))

    if not features:
        features.append((norm_text, 1.0))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        idx = val % dim
        sign = 1.0 if ((val >> 17) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    mag = math.sqrt(sum(v * v for v in vec))
    if mag > 1e-12:
        vec = [round(v / mag, 6) for v in vec]
    return vec


class MemoryEmbedder:
    """3-tier 384-d semantic embedder: local SentenceTransformer -> Gemini Embeddings -> L2 feature projection."""

    def __init__(self):
        self._cache: "OrderedDict[str, List[float]]" = OrderedDict()
        self._max_cache = 256
        self._gemini_client = None
        self._gemini_cooldown_until = 0.0

    def _get_gemini_client(self):
        if self._gemini_client is not None:
            return self._gemini_client
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            return None
        try:
            from google import genai
            self._gemini_client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
            return self._gemini_client
        except Exception:
            return None

    async def _embed_via_gemini(self, text: str) -> Optional[List[float]]:
        if time.time() < self._gemini_cooldown_until:
            return None
        client = self._get_gemini_client()
        if client is None:
            return None
        try:
            from google.genai import types
            resp = await asyncio.wait_for(
                client.aio.models.embed_content(
                    model=os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001"),
                    contents=text[:4000],
                    config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIM),
                ),
                timeout=6.0,
            )
            vals = list(resp.embeddings[0].values)
            if len(vals) == EMBEDDING_DIM:
                mag = math.sqrt(sum(x * x for x in vals))
                if mag > 1e-12:
                    return [round(float(x) / mag, 6) for x in vals]
        except Exception as e:
            err_l = str(e).lower()
            cooldown = 300.0 if any(k in err_l for k in ("429", "quota", "401", "403", "api_key")) else 30.0
            self._gemini_cooldown_until = time.time() + cooldown
            app_logger.debug(f"[MemoryEmbedder] Gemini embedding skipped ({e}); using local vector projection.")
        return None

    def _cache_put(self, key: str, vec: List[float]):
        self._cache[key] = vec
        self._cache.move_to_end(key)
        while len(self._cache) > self._max_cache:
            self._cache.popitem(last=False)

    async def embed(self, text: str) -> List[float]:
        clean = (text or "").strip()
        if not clean:
            return [0.0] * EMBEDDING_DIM

        cached = self._cache.get(clean)
        if cached is not None:
            self._cache.move_to_end(clean)
            return cached

        app_logger.debug(f"Generating embeddings for: {clean[:28]}...")

        model = _try_load_local_sentence_transformer()
        if model is not None:
            try:
                loop = asyncio.get_running_loop()
                emb = await loop.run_in_executor(None, model.encode, clean)
                vec = emb.tolist()
                if len(vec) == EMBEDDING_DIM:
                    self._cache_put(clean, vec)
                    return vec
            except Exception as e:
                app_logger.debug(f"[MemoryEmbedder] Local model encode fallback: {e}")

        gem_vec = await self._embed_via_gemini(clean)
        if gem_vec is not None:
            self._cache_put(clean, gem_vec)
            return gem_vec

        proj_vec = feature_hash_embedding(clean, dim=EMBEDDING_DIM)
        self._cache_put(clean, proj_vec)
        return proj_vec
