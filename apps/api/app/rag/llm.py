"""
TokenHarbor LLM & Vision Gateway (OpenAI-compatible REST + SSE).

All model calls in UniVerse RAG flow through this single module targeting
``https://tokenharbor.ai/v1`` (configurable via ``TOKENHARBOR_BASE_URL``):

  * Chat synthesis (streaming SSE) using the user's selected model:
    ``deepseek-v4.1-flash:free``, ``deepseek-v4.1-flash-1017``, or ``gpt-6-luna``
  * Fast tasks (query rewrite, borderline grading, upload auto-categorization)
  * Vision OCR transcription for scanned notices, Bijoy PDFs, and mobile photos

Design invariants:
  * Direct async ``httpx`` — zero heavy SDK/LiteLLM bloat, clean cancellation.
  * Transient errors (429 / 5xx / timeout) retry with jittered backoff before
    falling back to the next configured TokenHarbor model.
  * Mid-stream safety: once a stream yields its first token, a failure NEVER
    restarts another model and duplicates output.
  * Graceful degradation: if ``TOKENHARBOR_API_KEY`` is unset or every model
    fails, callers receive ``LLMError`` and fall back to a cited extractive answer.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx

from app.config import settings
from app.rag.models import allowed_models, default_model_id, fallback_chain

log = logging.getLogger(__name__)

_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_MAX_RETRIES_PER_MODEL = 2

_client: httpx.AsyncClient | None = None
_vision_semaphores: dict[int, asyncio.Semaphore] = {}

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class LLMError(Exception):
    """No TokenHarbor model could serve the request."""


@dataclass
class Completion:
    text: str
    provider: str
    model: str
    latency_ms: int


# ---------------------------------------------------------------------------
# Client lifecycle & status
# ---------------------------------------------------------------------------

def _base_url() -> str:
    return (settings.tokenharbor_base_url or "https://tokenharbor.ai/v1").rstrip("/")


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.tokenharbor_api_key.strip()}",
        "Content-Type": "application/json",
    }


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            base_url=_base_url(),
            timeout=httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None and not _client.is_closed:
        await _client.aclose()
    _client = None


def _vision_semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _vision_semaphores.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(max(1, settings.vision_max_concurrency))
        _vision_semaphores[loop_id] = sem
    return sem


def configured() -> bool:
    """True when a TokenHarbor API key is configured."""
    return bool((settings.tokenharbor_api_key or "").strip())


def available() -> bool:
    """True when TokenHarbor credentials and at least one model are configured."""
    return configured() and bool(allowed_models())


def provider_status() -> dict[str, object]:
    return {
        "provider": "tokenharbor",
        "base_url": _base_url(),
        "configured": configured(),
        "available": available(),
        "default_model": default_model_id(),
        "fast_model": settings.fast_model,
        "vision_model": settings.vision_model,
        "models": [spec.id for spec in allowed_models()],
    }


def _extract_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return "".join(parts).strip()
    return ""


def _extract_delta(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        return ""
    delta = choices[0].get("delta") or {}
    content = delta.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def _backoff(attempt: int) -> float:
    return min(8.0, (0.6 * (2**attempt)) + random.uniform(0.05, 0.35))


def _short_error(response: httpx.Response) -> str:
    try:
        data = response.json()
        err = data.get("error")
        if isinstance(err, dict) and err.get("message"):
            return f"HTTP {response.status_code}: {str(err['message'])[:240]}"
    except Exception:  # noqa: BLE001
        pass
    return f"HTTP {response.status_code}: {response.text[:200]}"


# ---------------------------------------------------------------------------
# Non-streaming completion
# ---------------------------------------------------------------------------

async def complete(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    tier: str = "fast",
    temperature: float = 0.1,
    max_tokens: int = 800,
    timeout: float = 60.0,
    response_format: dict[str, Any] | None = None,
    client: httpx.AsyncClient | None = None,
) -> Completion:
    """Try each model in the TokenHarbor fallback chain. Raises LLMError if all fail."""
    if not configured():
        raise LLMError("TOKENHARBOR_API_KEY is not configured")

    http = client or _get_client()
    chain = fallback_chain(model, tier=tier)
    errors: list[str] = []

    for candidate in chain:
        body: dict[str, Any] = {
            "model": candidate,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if response_format is not None:
            body["response_format"] = response_format

        attempt = 0
        stripped_rf = False
        while attempt <= _MAX_RETRIES_PER_MODEL:
            started = time.perf_counter()
            try:
                response = await http.post(
                    "/chat/completions",
                    headers=_headers(),
                    json=body,
                    timeout=timeout,
                )
                if response.status_code == 400 and "response_format" in body and not stripped_rf:
                    # P-007: strip unsupported response_format without burning a retry slot.
                    body.pop("response_format", None)
                    stripped_rf = True
                    continue

                if response.status_code in _RETRYABLE_STATUS:
                    err = _short_error(response)
                    if attempt < _MAX_RETRIES_PER_MODEL:
                        log.warning(
                            "tokenharbor transient error model=%s attempt=%d: %s",
                            candidate,
                            attempt + 1,
                            err,
                        )
                        await asyncio.sleep(_backoff(attempt))
                        attempt += 1
                        continue
                    errors.append(f"{candidate}: {err}")
                    break

                if response.status_code >= 400:
                    err = _short_error(response)
                    errors.append(f"{candidate}: {err}")
                    log.warning("tokenharbor rejected model=%s: %s", candidate, err)
                    break

                text = _extract_content(response.json())
                if not text:
                    errors.append(f"{candidate}: empty completion")
                    break

                latency = int((time.perf_counter() - started) * 1000)
                log.info(
                    "tokenharbor ok tier=%s model=%s latency=%dms",
                    tier,
                    candidate,
                    latency,
                )
                return Completion(
                    text=text,
                    provider="tokenharbor",
                    model=candidate,
                    latency_ms=latency,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < _MAX_RETRIES_PER_MODEL:
                    log.warning(
                        "tokenharbor transport retry model=%s attempt=%d: %s",
                        candidate,
                        attempt + 1,
                        exc,
                    )
                    await asyncio.sleep(_backoff(attempt))
                    attempt += 1
                    continue
                errors.append(f"{candidate}: {type(exc).__name__}: {exc}")
                log.warning("tokenharbor transport failed model=%s: %s", candidate, exc)
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{candidate}: {type(exc).__name__}: {exc}")
                log.warning("tokenharbor unexpected error model=%s: %s", candidate, exc)
                break

    raise LLMError("; ".join(errors[-4:]) or "No TokenHarbor models available")


# ---------------------------------------------------------------------------
# Streaming completion (with mid-stream no-duplication guarantee)
# ---------------------------------------------------------------------------

async def stream(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    tier: str = "smart",
    temperature: float = 0.15,
    max_tokens: int = 1200,
    timeout: float = 120.0,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[tuple[str, str, str]]:
    """
    Yield ``(token, provider, model)`` from TokenHarbor.

    Invariant: if a model fails *before* emitting its first token, fall through
    to the next model. If a model fails *after* emitting any token, stop
    immediately and raise ``LLMError`` — never concatenate a second answer.
    """
    if not configured():
        raise LLMError("TOKENHARBOR_API_KEY is not configured")

    http = client or _get_client()
    chain = fallback_chain(model, tier=tier)
    errors: list[str] = []

    for candidate in chain:
        body = {
            "model": candidate,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        started = False
        try:
            async with http.stream(
                "POST",
                "/chat/completions",
                headers=_headers(),
                json=body,
                timeout=timeout,
            ) as response:
                if response.status_code >= 400:
                    await response.aread()
                    err = _short_error(response)
                    errors.append(f"{candidate}: {err}")
                    log.warning("tokenharbor stream rejected model=%s: %s", candidate, err)
                    continue

                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    delta = _extract_delta(chunk)
                    if delta:
                        if not started:
                            started = True
                            log.info("tokenharbor stream started model=%s", candidate)
                        yield delta, "tokenharbor", candidate

            if started:
                return
            errors.append(f"{candidate}: stream produced no content")
            log.warning("tokenharbor empty stream model=%s", candidate)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            err = f"{candidate}: {type(exc).__name__}: {exc}"
            errors.append(err)
            log.warning("tokenharbor stream failed model=%s started=%s: %s", candidate, started, exc)
            if started:
                # Never restart another model mid-answer and duplicate text.
                raise LLMError(f"Stream interrupted mid-response ({err})") from exc

    raise LLMError("; ".join(errors[-4:]) or "No TokenHarbor models available")


# ---------------------------------------------------------------------------
# Structured JSON & Multimodal Vision OCR helpers
# ---------------------------------------------------------------------------

async def complete_json(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    max_tokens: int = 700,
    timeout: float = 25.0,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Request a JSON object from TokenHarbor and parse it defensively."""
    result = await complete(
        messages,
        model=model,
        tier="fast",
        temperature=0.0,
        max_tokens=max_tokens,
        timeout=timeout,
        response_format={"type": "json_object"},
        client=client,
    )
    cleaned = _FENCE_RE.sub("", result.text.strip()).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError(f"Model returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("Expected a JSON object from model")
    return parsed


_VISION_PROMPT = (
    "You are a precision bilingual OCR engine for a Bangladeshi university archive.\n"
    "Transcribe EVERY readable word, number, date, room code, course code, signature, "
    "stamp, and table from this document image into clean GitHub-Flavored Markdown.\n"
    "Strict rules:\n"
    "1. Preserve Bengali (বাংলা) and English text 100% verbatim — NEVER translate, "
    "summarize, paraphrase, or omit any line.\n"
    "2. Preserve Bengali conjuncts (যুক্তবর্ণ), spellings, and original numerals exactly.\n"
    "3. Convert any table, fee schedule, class routine, or exam timetable into a valid "
    "Markdown pipe table (| col1 | col2 |) keeping every row and cell aligned.\n"
    "4. Use # / ## headings for titles and section headers.\n"
    "5. Mark illegible words as [illegible] and official seals/stamps as [Seal: text].\n"
    "6. Output ONLY the Markdown transcription — no preamble, no explanation, no code fences."
)


async def vision_transcribe(
    image_bytes: bytes,
    *,
    mime: str = "image/png",
    page_hint: str = "",
    client: httpx.AsyncClient | None = None,
) -> str:
    """
    Transcribe a photographed notice, scanned page, or Bijoy PDF page using
    TokenHarbor's multimodal vision model (``gpt-6-luna``).
    """
    if not configured():
        raise LLMError("TOKENHARBOR_API_KEY is not configured for vision transcription")

    encoded = base64.b64encode(image_bytes).decode("ascii")
    prompt = _VISION_PROMPT
    if page_hint:
        prompt += f"\nContext hint: {page_hint}"

    messages: list[dict[str, Any]] = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime};base64,{encoded}",
                        "detail": "high",
                    },
                },
            ],
        }
    ]

    async with _vision_semaphore():
        result = await complete(
            messages,
            model=settings.vision_model,
            tier="vision",
            temperature=0.0,
            max_tokens=4000,
            timeout=120.0,
            client=client,
        )
    return _FENCE_RE.sub("", result.text.strip()).strip()
