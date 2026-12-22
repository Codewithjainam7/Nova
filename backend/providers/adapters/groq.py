import os
import time
from typing import AsyncGenerator, List
from groq import AsyncGroq

from backend.core.logger import app_logger
from backend.providers.interface import ProviderInterface
from backend.providers.schema import GenerationRequest, GenerationResponse, StreamingToken, ProviderType, UsageMetrics

_DEFAULT_GROQ_FALLBACKS = [
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
]


class GroqProvider(ProviderInterface):
    def __init__(self):
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise ValueError("GROQ_API_KEY not found in environment.")
        self.client = AsyncGroq(api_key=api_key)
        self._model_cooldowns: dict[str, float] = {}

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.GROQ

    async def check_health(self) -> bool:
        return True

    def _convert_messages(self, messages):
        return [{"role": msg.role.value, "content": msg.content} for msg in messages]

    def _candidate_models(self, requested_model: str | None) -> List[str]:
        primary = (requested_model or os.getenv("GROQ_DEFAULT_MODEL", "openai/gpt-oss-20b")).strip()
        env_fb = os.getenv("GROQ_MODEL_FALLBACKS", "").strip()
        fallbacks = [m.strip() for m in env_fb.split(",") if m.strip()] if env_fb else list(_DEFAULT_GROQ_FALLBACKS)
        ordered: List[str] = []
        for m in [primary, *fallbacks]:
            if m and m not in ordered:
                ordered.append(m)
        now = time.time()
        ready = [m for m in ordered if now >= self._model_cooldowns.get(m, 0.0)]
        # Never stall retrying all dead/rate-limited models sequentially — fail over in <1ms!
        return ready

    @staticmethod
    def _is_rotatable_error(err: Exception) -> bool:
        low = str(err).lower()
        return any(k in low for k in ("429", "rate_limit", "rate limit", "quota", "404", "does not exist", "not found", "503", "overloaded"))

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        messages = self._convert_messages(request.messages)

        # Ensure json directive if json_mode requested
        if getattr(request, "json_mode", False):
            has_json = any("json" in str(m.get("content", "")).lower() for m in messages)
            if not has_json:
                messages.insert(0, {"role": "system", "content": "You are a JSON assistant. Output valid JSON only."})

        max_tokens = request.max_tokens or 1500
        last_err: Exception | None = None
        candidates = self._candidate_models(request.model)
        if not candidates:
            raise RuntimeError("All Groq models are currently on cooldown.")
        for model_name in candidates:
            eff_max_tokens = max(max_tokens, 600) if "gpt-oss" in model_name else max_tokens
            kwargs = {
                "messages": messages,
                "model": model_name,
                "temperature": request.temperature,
                "max_tokens": eff_max_tokens,
                "stream": False,
            }
            if getattr(request, "json_mode", False):
                kwargs["response_format"] = {"type": "json_object"}
            try:
                try:
                    response = await self.client.chat.completions.create(**kwargs)
                except Exception as inner_e:
                    if "json" in str(inner_e).lower() and "response_format" in kwargs:
                        del kwargs["response_format"]
                        response = await self.client.chat.completions.create(**kwargs)
                    else:
                        raise inner_e

                usage = UsageMetrics()
                if response.usage:
                    usage.prompt_tokens = response.usage.prompt_tokens
                    usage.completion_tokens = response.usage.completion_tokens
                    usage.total_tokens = response.usage.total_tokens

                content = (response.choices[0].message.content or "").strip()
                if not content:
                    last_err = RuntimeError(f"Groq model '{model_name}' returned empty content.")
                    self._model_cooldowns[model_name] = time.time() + 120
                    app_logger.warning(f"[GroqProvider] Model '{model_name}' returned empty content; rotating to next model.")
                    continue

                return GenerationResponse(
                    content=content,
                    usage=usage,
                    provider_used=self.provider_type,
                    model_used=model_name,
                )
            except Exception as e:
                last_err = e
                if self._is_rotatable_error(e):
                    low_e = str(e).lower()
                    if "404" in low_e or "does not exist" in low_e:
                        cd_s = 600
                    elif "requests per day" in low_e or "(rpd)" in low_e:
                        cd_s = 600
                    elif "503" in low_e or "overloaded" in low_e:
                        cd_s = 20
                    else:
                        cd_s = 30
                    self._model_cooldowns[model_name] = time.time() + cd_s
                    app_logger.warning(f"[GroqProvider] Model '{model_name}' unavailable/limited (cd={cd_s}s); rotating to next model.")
                    continue
                raise

        if last_err is not None:
            raise last_err
        raise RuntimeError("No Groq models available.")

    async def generate_stream(self, request: GenerationRequest) -> AsyncGenerator[StreamingToken, None]:
        messages = self._convert_messages(request.messages)
        last_err: Exception | None = None
        chosen_model = None
        stream = None

        for model_name in self._candidate_models(request.model):
            try:
                stream = await self.client.chat.completions.create(
                    messages=messages,
                    model=model_name,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    stream=True,
                )
                chosen_model = model_name
                break
            except Exception as e:
                last_err = e
                if self._is_rotatable_error(e):
                    self._model_cooldowns[model_name] = time.time() + 600
                    app_logger.warning(f"[GroqProvider] Streaming model '{model_name}' limited; rotating.")
                    continue
                raise

        if stream is None or chosen_model is None:
            raise last_err or RuntimeError("No Groq models available for streaming.")

        async for chunk in stream:
            content = chunk.choices[0].delta.content or ""
            is_final = chunk.choices[0].finish_reason is not None

            yield StreamingToken(
                token=content,
                is_final=is_final,
                provider_used=self.provider_type,
                model_used=chosen_model,
            )
