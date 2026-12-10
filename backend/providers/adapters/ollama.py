"""
ADA Mark VII — Local Offline Ollama Provider Adapter.
Connects to http://127.0.0.1:11434 (Ollama REST API) with zero cloud dependency,
using lightweight 1.5B-3B quantized models (e.g. qwen2.5:3b / llama3.2:3b)
while yielding GPU VRAM automatically whenever FocusShield detects Gaming Mode.
"""

from __future__ import annotations

import json
import os
from typing import Any, AsyncGenerator, Dict, List
import httpx

from backend.core.logger import app_logger
from backend.providers.interface import ProviderInterface
from backend.providers.schema import (
    GenerationRequest,
    GenerationResponse,
    ProviderType,
    StreamingToken,
    UsageMetrics,
)


class OllamaProvider(ProviderInterface):
    def __init__(self, base_url: str | None = None, default_model: str | None = None):
        self.base_url = (base_url or os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")).rstrip("/")
        self.default_model = default_model or os.getenv("OLLAMA_DEFAULT_MODEL", "qwen2.5:3b")

    @property
    def provider_type(self) -> ProviderType:
        return ProviderType.OLLAMA

    def _is_paused_for_gaming(self) -> bool:
        try:
            from backend.core.focus_shield import focus_shield
            return focus_shield.mode == "gaming"
        except Exception:
            return False

    async def list_models(self) -> List[str]:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=1.0)) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                if resp.status_code == 200:
                    data = resp.json()
                    return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        except Exception:
            pass
        return []

    async def check_health(self) -> bool:
        if self._is_paused_for_gaming():
            return False
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(1.5, connect=0.8)) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                return resp.status_code == 200
        except Exception:
            return False

    async def get_status(self) -> Dict[str, Any]:
        paused = self._is_paused_for_gaming()
        models = [] if paused else await self.list_models()
        return {
            "provider": "ollama",
            "base_url": self.base_url,
            "default_model": self.default_model,
            "available": bool(models) if not paused else False,
            "paused_for_gaming": paused,
            "installed_models": models,
        }

    def _convert_messages(self, messages) -> List[Dict[str, str]]:
        out = []
        for m in messages:
            role = m.role.value if hasattr(m.role, "value") else str(m.role)
            out.append({"role": role, "content": m.content})
        return out

    async def generate(self, request: GenerationRequest) -> GenerationResponse:
        if self._is_paused_for_gaming():
            raise RuntimeError("Local Ollama inference is paused while Gaming Focus Shield is active to protect RTX 3050 VRAM.")

        model_name = request.model if (request.model and request.model != "default") else self.default_model
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": self._convert_messages(request.messages),
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens or 1024,
            },
        }
        if getattr(request, "json_mode", False):
            payload["format"] = "json"

        timeout = httpx.Timeout(request.timeout or 30.0, connect=1.5)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama error {resp.status_code}: {resp.text}")
            data = resp.json()
            msg = data.get("message") or {}
            content = msg.get("content", "")
            p_tok = int(data.get("prompt_eval_count") or 0)
            c_tok = int(data.get("eval_count") or 0)
            return GenerationResponse(
                content=content,
                usage=UsageMetrics(
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=p_tok + c_tok,
                    estimated_cost=0.0,
                ),
                provider_used=ProviderType.OLLAMA,
                model_used=model_name,
            )

    async def generate_stream(self, request: GenerationRequest) -> AsyncGenerator[StreamingToken, None]:
        if self._is_paused_for_gaming():
            raise RuntimeError("Local Ollama streaming paused during Gaming Focus Shield.")

        model_name = request.model if (request.model and request.model != "default") else self.default_model
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": self._convert_messages(request.messages),
            "stream": True,
            "options": {"temperature": request.temperature, "num_predict": request.max_tokens or 1024},
        }
        timeout = httpx.Timeout(request.timeout or 30.0, connect=1.5)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", f"{self.base_url}/api/chat", json=payload) as resp:
                if resp.status_code != 200:
                    err = await resp.aread()
                    raise RuntimeError(f"Ollama stream error {resp.status_code}: {err.decode('utf-8', errors='ignore')}")
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except Exception:
                        continue
                    text = (chunk.get("message") or {}).get("content", "")
                    done = bool(chunk.get("done", False))
                    if text:
                        yield StreamingToken(token=text, is_final=False)
                    if done:
                        yield StreamingToken(token="", is_final=True)
                        break
