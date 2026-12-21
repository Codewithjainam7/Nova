import os
import time
from typing import AsyncGenerator, List
from google import genai
from google.genai import types

from backend.core.logger import app_logger
from backend.providers.interface import ProviderInterface
from backend.providers.schema import GenerationRequest, GenerationResponse, StreamingToken, ProviderType, UsageMetrics

_DEFAULT_GEMINI_FALLBACKS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
]


class GeminiProvider(ProviderInterface):
    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("GEMINI_API_KEY not found in environment.")
        self.client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        self._model_cooldowns: dict[str, float] = {}

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.GEMINI

    async def check_health(self) -> bool:
        return True

    def _candidate_models(self, requested_model: str | None) -> List[str]:
        primary = (requested_model or os.getenv("GEMINI_DEFAULT_MODEL", "gemini-3.5-flash")).strip()
        env_fb = os.getenv("GEMINI_MODEL_FALLBACKS", "").strip()
        fallbacks = [m.strip() for m in env_fb.split(",") if m.strip()] if env_fb else list(_DEFAULT_GEMINI_FALLBACKS)
        ordered: List[str] = []
        for m in [primary, *fallbacks]:
            if m and m not in ordered:
                ordered.append(m)
        now = time.time()
        ready = [m for m in ordered if now >= self._model_cooldowns.get(m, 0.0)]
        return ready

    @staticmethod
    def _is_rotatable_error(err: Exception) -> bool:
        low = str(err).lower()
        return any(k in low for k in ("429", "resource_exhausted", "quota", "not found", "404", "not supported", "invalid", "503", "unavailable"))

    def _convert_messages(self, messages):
        # Gemini handles system instructions separately
        contents = []
        system_instruction = None
        for msg in messages:
            if msg.role.value == "system":
                system_instruction = msg.content
            else:
                parts = [types.Part.from_text(text=msg.content)]
                if getattr(msg, "images", None):
                    for img_bytes in msg.images:
                        parts.append(types.Part.from_bytes(data=img_bytes, mime_type="image/png"))

                contents.append(
                    types.Content(
                        role="user" if msg.role.value == "user" else "model",
                        parts=parts
                    )
                )
        return contents, system_instruction

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        contents, system_instruction = self._convert_messages(request.messages)

        config_kwargs = {
            "temperature": request.temperature,
            "max_output_tokens": request.max_tokens,
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction

        if getattr(request, "json_mode", False):
            config_kwargs["response_mime_type"] = "application/json"

        config = types.GenerateContentConfig(**config_kwargs)

        last_err: Exception | None = None
        candidates = self._candidate_models(request.model)
        if not candidates:
            raise RuntimeError("All Gemini models are currently on cooldown.")
        for target_model in candidates:
            try:
                response = await self.client.aio.models.generate_content(
                    model=target_model,
                    contents=contents,
                    config=config,
                )
                usage = UsageMetrics()
                if hasattr(response, "usage_metadata") and response.usage_metadata:
                    usage.prompt_tokens = response.usage_metadata.prompt_token_count
                    usage.completion_tokens = response.usage_metadata.candidates_token_count
                    usage.total_tokens = response.usage_metadata.total_token_count

                return GenerationResponse(
                    content=response.text or "",
                    usage=usage,
                    provider_used=self.provider_type,
                    model_used=target_model,
                )
            except Exception as e:
                last_err = e
                if self._is_rotatable_error(e):
                    low_e = str(e).lower()
                    cd_s = 25 if ("503" in low_e or "unavailable" in low_e or "overloaded" in low_e) else 180
                    self._model_cooldowns[target_model] = time.time() + cd_s
                    app_logger.warning(f"[GeminiProvider] Model '{target_model}' unavailable/limited (cd={cd_s}s); rotating to next model.")
                    continue
                raise

        if last_err is not None:
            raise last_err
        raise RuntimeError("No Gemini models available.")

    async def generate_stream(self, request: GenerationRequest) -> AsyncGenerator[StreamingToken, None]:
        contents, system_instruction = self._convert_messages(request.messages)

        config_kwargs = {
            "temperature": request.temperature,
            "max_output_tokens": request.max_tokens,
        }
        if system_instruction:
            config_kwargs["system_instruction"] = system_instruction

        config = types.GenerateContentConfig(**config_kwargs)
        last_err: Exception | None = None
        chosen_model = None
        stream_iter = None

        for model_name in self._candidate_models(request.model):
            try:
                stream_iter = await self.client.aio.models.generate_content_stream(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
                chosen_model = model_name
                break
            except Exception as e:
                last_err = e
                if self._is_rotatable_error(e):
                    self._model_cooldowns[model_name] = time.time() + 600
                    app_logger.warning(f"[GeminiProvider] Streaming model '{model_name}' limited; rotating.")
                    continue
                raise

        if stream_iter is None or chosen_model is None:
            raise last_err or RuntimeError("No Gemini models available for streaming.")

        async for chunk in stream_iter:
            usage = None
            if hasattr(chunk, "usage_metadata") and chunk.usage_metadata:
                usage = UsageMetrics(
                    prompt_tokens=chunk.usage_metadata.prompt_token_count,
                    completion_tokens=chunk.usage_metadata.candidates_token_count,
                    total_tokens=chunk.usage_metadata.total_token_count,
                )

            yield StreamingToken(
                token=chunk.text,
                is_final=bool(usage),
                usage=usage,
                provider_used=self.provider_type,
                model_used=chosen_model,
            )
