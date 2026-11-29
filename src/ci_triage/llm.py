"""Minimal Anthropic Messages API client using only the standard library.

(The official SDK and httpx are not required, which keeps setup to one API key.)
Requests run through KillSwitch.run_cancellable, so the switch cancels a call in flight.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .killswitch import KillSwitch
from .sanitizer import redact_secrets

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
RETRY_STATUS = {408, 429, 500, 502, 503, 504, 529}


class LLMError(Exception):
    pass


@dataclass
class LLMResponse:
    content: list
    stop_reason: str
    input_tokens: int
    output_tokens: int


class AnthropicClient:
    def __init__(self, api_key: str, model: str, kill: KillSwitch, max_tokens: int = 4096,
                 request_timeout: float = 90.0, retries: int = 3, url: str = API_URL):
        self.api_key, self.model, self.kill = api_key, model, kill
        self.max_tokens, self.request_timeout, self.retries, self.url = max_tokens, request_timeout, retries, url

    def create(self, system: str, messages: list, tools: list, timeout: float | None = None) -> LLMResponse:
        if not self.api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set (copy .env.example to .env and fill it in)")
        payload = json.dumps({"model": self.model, "max_tokens": self.max_tokens, "system": system,
                              "messages": messages, "tools": tools}).encode("utf-8")
        last = "unknown error"
        for attempt in range(self.retries):
            self.kill.check("before_model_request")
            try:
                data = self.kill.run_cancellable(lambda: self._post(payload), timeout=timeout or self.request_timeout + 5)
                return self._parse(data)
            except _Retryable as exc:
                last = str(exc)
                for _ in range(int((2 ** attempt) / 0.1)):  # 1s, 2s, 4s, interruptible
                    self.kill.check("model_retry_wait")
                    time.sleep(0.1)
        raise LLMError(f"model request failed after {self.retries} attempts: {last}")

    def _post(self, payload: bytes) -> dict:
        req = urllib.request.Request(
            self.url, data=payload, method="POST",
            headers={"content-type": "application/json", "x-api-key": self.api_key, "anthropic-version": API_VERSION},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.request_timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = redact_secrets(exc.read().decode("utf-8", "replace"))[:500]
            if exc.code in RETRY_STATUS:
                raise _Retryable(f"HTTP {exc.code}: {body}") from None
            raise LLMError(f"HTTP {exc.code}: {body}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise _Retryable(f"network error: {exc}") from None

    @staticmethod
    def _parse(data: dict) -> LLMResponse:
        blocks = []
        for block in data.get("content", []):
            if block.get("type") == "text":
                blocks.append({"type": "text", "text": block.get("text", "")})
            elif block.get("type") == "tool_use":
                blocks.append({"type": "tool_use", "id": block["id"], "name": block["name"], "input": block.get("input", {})})
        usage = data.get("usage", {})
        return LLMResponse(blocks, data.get("stop_reason", ""), int(usage.get("input_tokens", 0)),
                           int(usage.get("output_tokens", 0)))


class _Retryable(Exception):
    pass


class OpenAICompatClient:
    """Chat-completions client for any OpenAI-compatible endpoint (Gemini, Groq, OpenRouter, local servers).

    Translates the agent's Anthropic-style messages and tool schemas to chat-completions format and back,
    so the agent loop is identical whichever provider is used.
    """

    def __init__(self, api_key: str, model: str, kill: KillSwitch, base_url: str, max_tokens: int = 4096,
                 request_timeout: float = 90.0, retries: int = 4):
        self.api_key, self.model, self.kill = api_key, model, kill
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.max_tokens, self.request_timeout, self.retries = max_tokens, request_timeout, retries

    # ---- translation
    @staticmethod
    def _to_openai_messages(system: str, messages: list) -> list:
        out = [{"role": "system", "content": system}]
        for m in messages:
            content = m["content"]
            if isinstance(content, str):
                out.append({"role": m["role"], "content": content})
                continue
            if m["role"] == "assistant":
                text = " ".join(b["text"] for b in content if b["type"] == "text").strip()
                calls = [{"id": b["id"], "type": "function",
                          "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))}}
                         for b in content if b["type"] == "tool_use"]
                msg = {"role": "assistant", "content": text or None}
                if calls:
                    msg["tool_calls"] = calls
                out.append(msg)
            else:
                for b in content:
                    if b["type"] == "tool_result":
                        out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": str(b["content"])})
                    elif b["type"] == "text":
                        out.append({"role": "user", "content": b["text"]})
        return out

    @staticmethod
    def _to_openai_tools(tools: list) -> list:
        return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                  "parameters": t["input_schema"]}} for t in tools]

    @staticmethod
    def _parse(data: dict) -> LLMResponse:
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        blocks = []
        if msg.get("content"):
            blocks.append({"type": "text", "text": msg["content"]})
        for i, call in enumerate(msg.get("tool_calls") or []):
            fn = call.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            blocks.append({"type": "tool_use", "id": call.get("id") or f"call_{i}", "name": fn.get("name", ""), "input": args})
        usage = data.get("usage") or {}
        return LLMResponse(blocks, choice.get("finish_reason") or "", int(usage.get("prompt_tokens", 0)),
                           int(usage.get("completion_tokens", 0)))

    # ---- transport
    def create(self, system: str, messages: list, tools: list, timeout: float | None = None) -> LLMResponse:
        if not self.api_key:
            raise LLMError("LLM_API_KEY is not set (copy .env.example to .env and fill it in)")
        payload = json.dumps({"model": self.model, "max_tokens": self.max_tokens,
                              "messages": self._to_openai_messages(system, messages),
                              "tools": self._to_openai_tools(tools)}).encode("utf-8")
        last = "unknown error"
        for attempt in range(self.retries):
            self.kill.check("before_model_request")
            try:
                data = self.kill.run_cancellable(lambda: self._post(payload), timeout=timeout or self.request_timeout + 5)
                return self._parse(data)
            except _Retryable as exc:
                last = str(exc)
                for _ in range(int(min(2 ** attempt * 2, 20) / 0.1)):   # free tiers rate-limit: wait 2s, 4s, 8s...
                    self.kill.check("model_retry_wait")
                    time.sleep(0.1)
        raise LLMError(f"model request failed after {self.retries} attempts: {last}")

    def _post(self, payload: bytes) -> dict:
        req = urllib.request.Request(self.url, data=payload, method="POST",
                                     headers={"content-type": "application/json",
                                              "authorization": f"Bearer {self.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=self.request_timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = redact_secrets(exc.read().decode("utf-8", "replace"))[:500]
            if exc.code in RETRY_STATUS:
                raise _Retryable(f"HTTP {exc.code}: {body}") from None
            raise LLMError(f"HTTP {exc.code}: {body}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise _Retryable(f"network error: {exc}") from None


def make_client(cfg, kill: KillSwitch):
    if cfg.provider == "openai":
        if not cfg.base_url:
            raise LLMError("CITRIAGE_BASE_URL is required when CITRIAGE_PROVIDER=openai")
        return OpenAICompatClient(cfg.api_key, cfg.model, kill, cfg.base_url)
    return AnthropicClient(cfg.api_key, cfg.model, kill)
