import asyncio
import time
from typing import AsyncGenerator
from backend.providers.schema import CognitiveDomain, GenerationRequest, GenerationResponse, StreamingToken, ProviderType
from backend.providers.registry import ProviderRegistry
from backend.providers.factory import ProviderFactory
from backend.providers.metrics import ProviderMetrics
from backend.providers.rate_limit import RateLimitManager
from backend.providers.fallback import FallbackManager
from backend.providers.selector import ProviderSelector
from backend.providers.streaming import StreamingManager
from backend.providers.health import ProviderHealthMonitor
from backend.core.logger import app_logger

class AIProviderManager:
    """
    Central orchestration for all AI / LLM Provider communications.
    No other subsystem calls LLMs directly.
    """
    def __init__(self):
        self.registry = ProviderRegistry()
        self.metrics = ProviderMetrics()
        self.rate_limiter = RateLimitManager()
        self.fallback_manager = FallbackManager(self.registry)
        self.selector = ProviderSelector(self.registry)
        self.streaming_manager = StreamingManager()
        self.health_monitor = ProviderHealthMonitor(self.registry)
        self._cooldowns = {}
        self._bootstrapped = False

    def bootstrap(self):
        """Register default/configured providers idempotently."""
        if self._bootstrapped:
            return
        self._bootstrapped = True
        try:
            openrouter_provider = ProviderFactory.create(ProviderType.OPENROUTER)
            self.registry.register_provider(openrouter_provider)
        except Exception as e:
            app_logger.warning(f"Failed to bootstrap OpenRouter: {e}")

        try:
            groq_provider = ProviderFactory.create(ProviderType.GROQ)
            self.registry.register_provider(groq_provider)
        except Exception as e:
            app_logger.warning(f"Failed to bootstrap Groq: {e}")

        try:
            gemini_provider = ProviderFactory.create(ProviderType.GEMINI)
            self.registry.register_provider(gemini_provider)
        except Exception as e:
            app_logger.warning(f"Failed to bootstrap Gemini: {e}")

        try:
            ollama_provider = ProviderFactory.create(ProviderType.OLLAMA)
            self.registry.register_provider(ollama_provider)
        except Exception as e:
            app_logger.debug(f"Ollama local adapter skipped: {e}")

        # Configure multi-model fallback cascade: OpenRouter -> Groq -> Gemini -> Ollama (offline local fallback)
        self.fallback_manager.register_fallback(ProviderType.OPENROUTER, ProviderType.GROQ)
        self.fallback_manager.register_fallback(ProviderType.GROQ, ProviderType.GEMINI)
        self.fallback_manager.register_fallback(ProviderType.GEMINI, ProviderType.OLLAMA)
        self.fallback_manager.register_fallback(ProviderType.OLLAMA, ProviderType.OPENROUTER)

    async def get_ollama_status(self) -> dict:
        ollama_p = self.registry.get_provider(ProviderType.OLLAMA)
        if not ollama_p:
            return {"available": False, "installed_models": [], "paused_for_gaming": False}
        if hasattr(ollama_p, "get_status"):
            return await ollama_p.get_status()
        ok = await ollama_p.check_health()
        return {"available": ok, "installed_models": []}

    def _default_model_for_provider(self, provider_type: ProviderType) -> str:
        import os
        if provider_type == ProviderType.GROQ:
            return os.getenv("GROQ_DEFAULT_MODEL", "openai/gpt-oss-120b")
        elif provider_type == ProviderType.GEMINI:
            return os.getenv("GEMINI_DEFAULT_MODEL", "gemini-3.5-flash")
        elif provider_type == ProviderType.OPENROUTER:
            return os.getenv("OPENROUTER_DEFAULT_MODEL", "nvidia/nemotron-3.5-super-vl:free")
        elif provider_type == ProviderType.OLLAMA:
            return os.getenv("OLLAMA_DEFAULT_MODEL", "qwen2.5:3b")
        return "default"

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        """Standard unary generation with fallback and cognitive domain selection."""
        target_type = request.provider_type
        domain = getattr(request, "cognitive_domain", None)

        # Respect active cooldowns for both explicit and automatic provider selection
        now_ts = time.time()
        provider = None
        if target_type and now_ts < self._cooldowns.get(target_type, 0):
            candidate = self.fallback_manager.get_fallback(target_type)
            hops = 0
            while candidate and now_ts < self._cooldowns.get(candidate.provider_type, 0) and hops < 4:
                candidate = self.fallback_manager.get_fallback(candidate.provider_type)
                hops += 1
            if candidate and now_ts >= self._cooldowns.get(candidate.provider_type, 0):
                app_logger.info(f"Provider {target_type.value} is on rate-limit cooldown. Using {candidate.provider_type.value}")
                provider = candidate
            else:
                raise RuntimeError("All AI providers failed.")
        else:
            initial = self.selector.select(force_provider=target_type, domain=domain)
            if not target_type and now_ts < self._cooldowns.get(initial.provider_type, 0):
                candidate = self.fallback_manager.get_fallback(initial.provider_type)
                seen = {initial.provider_type}
                while candidate and candidate.provider_type not in seen:
                    seen.add(candidate.provider_type)
                    if candidate.provider_type == ProviderType.OLLAMA:
                        try:
                            if not await candidate.check_health():
                                candidate = self.fallback_manager.get_fallback(candidate.provider_type)
                                continue
                        except Exception:
                            candidate = self.fallback_manager.get_fallback(candidate.provider_type)
                            continue
                    if now_ts >= self._cooldowns.get(candidate.provider_type, 0):
                        provider = candidate
                        break
                    candidate = self.fallback_manager.get_fallback(candidate.provider_type)
                if provider is None:
                    # Half-open circuit breaker: pick the provider whose cooldown expires soonest instead of deadlocking
                    non_ollama = [
                        pt for pt in self.registry.providers.keys()
                        if pt != ProviderType.OLLAMA
                    ]
                    if non_ollama:
                        soonest = min(non_ollama, key=lambda pt: self._cooldowns.get(pt, 0.0))
                        provider = self.registry.get_provider(soonest)
                        app_logger.warning(f"All providers cooled down; probing soonest ({soonest.value}) once.")
                    else:
                        raise RuntimeError("All AI providers failed.")
            else:
                provider = initial

        # Ensure model is valid for the chosen provider
        if not request.model or (target_type and provider.provider_type != target_type):
            if provider.provider_type == ProviderType.GEMINI and domain == CognitiveDomain.REFLEX:
                request.model = "gemini-3.5-flash-lite"
            else:
                request.model = self._default_model_for_provider(provider.provider_type)

        retries_left = request.retry_count
        attempted_providers = {provider.provider_type}

        while retries_left >= 0:
            try:
                self.metrics.requests_made += 1
                await self.rate_limiter.wait_if_needed(provider.provider_type)

                app_logger.debug(f"Calling provider {provider.provider_type.value} (model: {request.model})")

                response = await asyncio.wait_for(provider.generate(request), timeout=request.timeout)

                # Guard against empty completions (e.g. reasoning models exhausting small token caps)
                if not (getattr(response, "content", None) or "").strip():
                    raise RuntimeError(f"Provider {provider.provider_type.value} returned empty content.")

                # Record metrics
                self.metrics.token_tracker.record_usage(provider.provider_type, response.usage)
                return response

            except asyncio.TimeoutError:
                app_logger.error(f"Provider {provider.provider_type.value} timed out. Cooling down 25s and failing over.")
                self._cooldowns[provider.provider_type] = time.time() + 25
                retries_left = -1
            except Exception as e:
                err_msg = str(e)
                app_logger.error(f"Provider {provider.provider_type.value} failed: {err_msg}")
                err_low = err_msg.lower()
                # Immediate failover on rate limits, auth issues, or bad model IDs
                if "429" in err_msg or "resource_exhausted" in err_low or "quota" in err_low:
                    app_logger.warning(f"Rate limit exceeded for {provider.provider_type.value}. Applying 10m cooldown.")
                    self._cooldowns[provider.provider_type] = time.time() + 600
                    retries_left = -1
                elif any(k in err_low for k in ["404", "401", "403", "not_found", "not found", "does not exist", "invalid_api_key"]):
                    app_logger.warning(f"Unrecoverable provider/model error on {provider.provider_type.value}. Failing over immediately.")
                    self._cooldowns[provider.provider_type] = time.time() + 120
                    retries_left = -1
                else:
                    retries_left -= 1

            if retries_left < 0:
                # Trigger Fallback (cycle-safe)
                self.metrics.fallbacks_triggered += 1
                fallback_provider = self.fallback_manager.get_fallback(provider.provider_type)
                # Walk chain to find an unattempted, non-cooled-down provider
                hops = 0
                now_hop = time.time()
                while fallback_provider and (
                    fallback_provider.provider_type in attempted_providers
                    or now_hop < self._cooldowns.get(fallback_provider.provider_type, 0)
                ) and hops < 4:
                    attempted_providers.add(fallback_provider.provider_type)
                    fallback_provider = self.fallback_manager.get_fallback(fallback_provider.provider_type)
                    hops += 1
                if fallback_provider and fallback_provider.provider_type not in attempted_providers:
                    # Skip local Ollama fallback quickly if its daemon isn't running or gaming mode paused it
                    if fallback_provider.provider_type == ProviderType.OLLAMA:
                        try:
                            if not await fallback_provider.check_health():
                                attempted_providers.add(ProviderType.OLLAMA)
                                fallback_provider = self.fallback_manager.get_fallback(ProviderType.OLLAMA)
                        except Exception:
                            attempted_providers.add(ProviderType.OLLAMA)
                            fallback_provider = self.fallback_manager.get_fallback(ProviderType.OLLAMA)
                if fallback_provider and fallback_provider.provider_type not in attempted_providers:
                    app_logger.warning(f"Failing over from {provider.provider_type.value} to {fallback_provider.provider_type.value}")
                    provider = fallback_provider
                    attempted_providers.add(provider.provider_type)
                    if provider.provider_type == ProviderType.GEMINI and domain == CognitiveDomain.REFLEX:
                        request.model = "gemini-3.5-flash-lite"
                    else:
                        request.model = self._default_model_for_provider(provider.provider_type)
                    retries_left = request.retry_count
                else:
                    app_logger.critical("All AI providers exhausted.")
                    raise RuntimeError("All AI providers failed.")

    async def generate_stream(self, request: GenerationRequest) -> AsyncGenerator[StreamingToken, None]:
        """Streaming generation with failover."""
        provider = self.selector.select(request.provider_type)

        try:
            self.metrics.requests_made += 1
            await self.rate_limiter.wait_if_needed(provider.provider_type)
            app_logger.debug(f"Streaming from provider {provider.provider_type.value}")

            raw_stream = provider.generate_stream(request)

            async for chunk in self.streaming_manager.process_stream(raw_stream, request.timeout):
                if chunk.is_final and chunk.usage:
                    self.metrics.token_tracker.record_usage(provider.provider_type, chunk.usage)
                yield chunk

        except Exception as e:
            app_logger.error(f"Streaming failed on {provider.provider_type.value}: {str(e)}")
            # Fallback logic for streaming is complex (we can't just restart if partial data sent)
            # For simplicity, raise the error.
            raise
