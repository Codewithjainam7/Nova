from typing import List
from backend.memory.schema import MemoryQuery, MemoryItem
from backend.memory.store import MemoryStore, MemoryCache
from backend.memory.embedder import MemoryEmbedder
from backend.memory.ranker import MemoryRanker
from backend.core.logger import app_logger
from datetime import datetime

class MemoryRetriever:
    """Handles querying and ranking memories."""
    def __init__(self, store: MemoryStore, cache: MemoryCache, embedder: MemoryEmbedder, ranker: MemoryRanker):
        self.store = store
        self.cache = cache
        self.embedder = embedder
        self.ranker = ranker

    async def retrieve(self, query: MemoryQuery) -> List[MemoryItem]:
        app_logger.info(f"Retrieving memory for query: {query.query_text}")

        # 1. Embed query
        query_embedding = await self.embedder.embed(query.query_text)

        # 2. Vector Search with real cosine similarity scores
        if hasattr(self.store, "search_with_scores"):
            scored_pairs = await self.store.search_with_scores(query, query_embedding)
            results = [item for item, _ in scored_pairs]
            base_scores = [sim for _, sim in scored_pairs]
        else:
            results = await self.store.search(query, query_embedding)
            base_scores = [0.75] * len(results)

        if not results:
            return []

        # 3. Update access times cleanly
        now = datetime.now()
        for item in results:
            item.last_accessed_at = now
            await self.store.update(item)

        # 4. Hybrid Ranking using actual vector similarities, recency, and importance
        ranked = self.ranker.rank(results, base_scores)

        # 5. Top K
        return ranked[:query.top_k]
