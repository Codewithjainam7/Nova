from typing import Any, Dict, List, Optional
import re

from backend.core.logger import app_logger
from backend.memory.schema import MemoryItem, MemoryType
from backend.memory.store import MemoryStore


class MemorySummarizer:
    """Summarizes related memory items via AI provider with deterministic offline sentence-merge fallback."""

    async def summarize_async(self, items: List[MemoryItem], provider_manager=None) -> str:
        if not items:
            return ""
        raw_lines = [it.content.strip() for it in items if getattr(it, "content", None) and it.content.strip()]
        if not raw_lines:
            return ""
        if len(raw_lines) == 1:
            return raw_lines[0]

        if provider_manager is not None:
            try:
                from backend.providers.schema import CognitiveDomain, GenerationRequest, Message, Role
                bullets = "\n".join(f"- {ln[:240]}" for ln in raw_lines[:15])
                req = GenerationRequest(
                    messages=[
                        Message(
                            role=Role.USER,
                            content=(
                                "Distill these related user/system memory notes into 1-2 crisp, factual summary sentences "
                                "preserving names, preferences, projects, and technical facts:\n" + bullets
                            ),
                        )
                    ],
                    cognitive_domain=CognitiveDomain.SOCIAL_SYNTHESIS,
                    temperature=0.25,
                    max_tokens=160,
                    timeout=8.0,
                )
                resp = await provider_manager.generate(req)
                if resp and resp.content and resp.content.strip():
                    return resp.content.strip()
            except Exception as e:
                app_logger.debug(f"[MemorySummarizer] LLM summary fallback: {e}")

        return self.summarize(items)

    def summarize(self, items: List[MemoryItem]) -> str:
        seen = set()
        parts: List[str] = []
        for it in items:
            txt = re.sub(r"\s+", " ", (it.content or "")).strip().rstrip(".")
            key = txt.lower()
            if txt and key not in seen:
                seen.add(key)
                parts.append(txt)
        return "; ".join(parts[:6]) + ("." if parts else "")


class MemoryConsolidator:
    """Deduplicates redundant memories and merges older conversation/working batches into semantic facts."""

    def __init__(self, store: MemoryStore, summarizer: MemorySummarizer, embedder=None, provider_manager=None):
        self.store = store
        self.summarizer = summarizer
        self.embedder = embedder
        self.provider_manager = provider_manager

    async def consolidate(self, min_batch_size: int = 4) -> Dict[str, Any]:
        app_logger.info("Running semantic memory consolidation routine.")
        all_items = self.store.get_all()
        if not all_items:
            return {"status": "ok", "duplicates_removed": 0, "consolidated_groups": 0}

        # 1. Exact/normalized duplicate cleanup (retaining highest-importance / newest copy)
        by_norm: Dict[str, List[MemoryItem]] = {}
        for it in all_items:
            norm = re.sub(r"\s+", " ", (it.content or "")).strip().lower()
            if not norm:
                continue
            by_norm.setdefault(norm, []).append(it)

        duplicates_removed = 0
        surviving_ids = set()
        for _, group in by_norm.items():
            group.sort(key=lambda x: (float(x.importance or 0.0), x.created_at), reverse=True)
            keep = group[0]
            surviving_ids.add(keep.memory_id)
            for dup in group[1:]:
                await self.store.delete(dup.memory_id)
                duplicates_removed += 1

        # 2. Consolidate batches of ephemeral CONVERSATION/WORKING memories into concise SEMANTIC_MEMORY entries
        ephemeral = [
            it for it in all_items
            if it.memory_id in surviving_ids
            and it.memory_type in (MemoryType.CONVERSATION_MEMORY, MemoryType.WORKING_MEMORY, MemoryType.TEMPORARY_MEMORY)
        ]
        ephemeral.sort(key=lambda x: x.created_at)

        consolidated_groups = 0
        # Keep the newest 2 ephemeral entries untouched; merge older batches of >= min_batch_size
        candidates = ephemeral[:-2] if len(ephemeral) > min_batch_size else []
        for idx in range(0, len(candidates), min_batch_size):
            batch = candidates[idx : idx + min_batch_size]
            if len(batch) < min_batch_size:
                break
            summary_text = await self.summarizer.summarize_async(batch, provider_manager=self.provider_manager)
            if not summary_text:
                continue
            emb = await self.embedder.embed(summary_text) if self.embedder is not None else None
            consolidated = MemoryItem(
                memory_type=MemoryType.SEMANTIC_MEMORY,
                content=summary_text,
                metadata={"consolidated_from": len(batch), "source": "consolidator"},
                embedding=emb,
                importance=max(float(b.importance or 0.5) for b in batch),
            )
            await self.store.add(consolidated)
            for old_item in batch:
                await self.store.delete(old_item.memory_id)
            consolidated_groups += 1

        return {
            "status": "ok",
            "duplicates_removed": duplicates_removed,
            "consolidated_groups": consolidated_groups,
        }
