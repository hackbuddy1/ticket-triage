"""LLM access: one call method, full logging, recording and replay. Standard library only.

Providers: gemini, openai (and compatible servers), anthropic, offline_stub.
"""
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from .io_utils import read_json, write_json
from .stages import now
from .stub import stub_response

DEFAULT_MODELS = {"gemini": "gemini-3.5-flash-lite", "openai": "gpt-4.1-mini",
                  "anthropic": "claude-haiku-5-5", "offline_stub": "keyword-template-v1"}
KEY_NAMES = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
RETRY_WAITS = (5, 15)  # seconds, for rate limits and temporary errors
BREAKER_LIMIT = 2      # after this many failed calls in a row, stop trying the network


class LLMConfigError(RuntimeError):
    """Wrong key or model. Retrying cannot help, so the run stops with a clear message."""


class LLMCallError(RuntimeError):
    """A call failed. Affected tickets fall back to a human."""


def choose_provider(requested=None):
    requested = requested or os.environ.get("LLM_PROVIDER") or ""
    if requested:
        if requested not in DEFAULT_MODELS:
            raise LLMConfigError(f"Unknown provider {requested!r}. Use one of {', '.join(DEFAULT_MODELS)}")
        if requested in KEY_NAMES and not os.environ.get(KEY_NAMES[requested]):
            raise LLMConfigError(f"Provider {requested} needs {KEY_NAMES[requested]} to be set")
        return requested
    return next((p for p, key in KEY_NAMES.items() if os.environ.get(key)), "offline_stub")


def _post(url, headers, body):
    request = urllib.request.Request(url, json.dumps(body).encode("utf-8"),
                                     {"Content-Type": "application/json", **headers})
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            if exc.code in (401, 403, 404) or (exc.code == 400 and "api key" in detail.lower()):
                raise LLMConfigError(f"HTTP {exc.code}: {detail}") from exc
            error = f"HTTP {exc.code}: {detail}"
            retry = exc.code == 429 or exc.code >= 500
        except (urllib.error.URLError, OSError, ValueError) as exc:
            error, retry = f"{type(exc).__name__}: {exc}", True
        if not retry or attempt == len(RETRY_WAITS):
            raise LLMCallError(error)
        time.sleep(RETRY_WAITS[attempt])


def _call_provider(provider, model, system, user):
    if provider == "offline_stub":
        return stub_response(user)
    key = os.environ[KEY_NAMES[provider]]
    try:
        if provider == "gemini":
            base = os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta")
            data = _post(f"{base}/models/{model}:generateContent", {"x-goog-api-key": key}, {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0}})
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if provider == "openai":
            base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
            data = _post(f"{base}/chat/completions", {"Authorization": f"Bearer {key}"}, {
                "model": model, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
            return data["choices"][0]["message"]["content"] or ""
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1")
        data = _post(f"{base}/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, {
            "model": model, "max_tokens": 8000, "system": system,
            "messages": [{"role": "user", "content": user}]})
        return "".join(p.get("text", "") for p in data["content"])
    except (KeyError, IndexError, TypeError) as exc:
        # For example, a provider safety filter blocked the answer.
        raise LLMCallError(f"Response had no usable text ({type(exc).__name__})") from exc


class LLMClient:
    def __init__(self, provider, model, out_dir, replay=False):
        self.provider, self.replay = provider, replay
        self.model = model or os.environ.get("LLM_MODEL") or DEFAULT_MODELS[provider]
        if provider == "offline_stub":
            self.model = DEFAULT_MODELS[provider]
        self.log_path = Path(out_dir) / "llm_calls.jsonl"
        self.recordings = Path(out_dir) / "llm_recordings"
        self.failures_in_a_row = 0
        self.failed_calls = 0
        self.answered_by = provider  # real provider of the last answer, also during replay
        self.log_path.write_text("", encoding="utf-8")

    def call(self, stage, ticket_ids, system, user, input_artifacts, output_artifact):
        """Return the raw response text, or None if the call failed. Always logs one record."""
        prompt_hash = hashlib.sha256(f"{system}\n---\n{user}".encode("utf-8")).hexdigest()
        recording = self.recordings / f"{prompt_hash[:24]}.json"
        provider, model = self.provider, self.model
        timestamp, started = now(), time.monotonic()
        text, error = None, None
        try:
            if self.replay:
                if not recording.exists():
                    raise LLMConfigError(f"--replay: no recording for this {stage} prompt. The input or the "
                                         "prompts changed since the recorded run. Run without --replay.")
                saved = read_json(recording)
                provider, model, text, error = (saved[k] for k in ("provider", "model", "response", "error"))
            elif self.failures_in_a_row >= BREAKER_LIMIT:
                error = "Skipped: earlier calls in this run kept failing"
            else:
                try:
                    text = _call_provider(provider, model, system, user)
                    self.failures_in_a_row = 0
                except LLMCallError as exc:
                    error = str(exc)
                    self.failures_in_a_row += 1
        except LLMConfigError as exc:
            error = str(exc)
            raise
        finally:
            self.failed_calls += bool(error)
            record = {
                "stage": stage, "ticket_ids": ticket_ids, "timestamp": timestamp,
                "provider": provider, "model": model, "prompt_hash": prompt_hash,
                "input_artifacts": input_artifacts, "output_artifact": output_artifact,
                "status": "error" if error else "ok", "error": error, "replayed": self.replay,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self.answered_by = provider
        if not self.replay:
            write_json(recording, {"stage": stage, "provider": provider, "model": model, "system": system,
                                   "user": user, "response": text, "error": error})
        return text


def parse_results(text):
    """Read {"results": [...]} from a model reply. Tolerates code fences. Returns [] if unusable."""
    if not text:
        return []
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 else None
    except (json.JSONDecodeError, RecursionError):
        return []
    results = data.get("results") if isinstance(data, dict) else None
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


def index_results(results, allowed_ids):
    """First answer per known ticket. Invented or repeated ids are ignored."""
    indexed = {}
    for item in results:
        ticket_id = item.get("ticket_id")
        if isinstance(ticket_id, str) and ticket_id in allowed_ids and ticket_id not in indexed:
            indexed[ticket_id] = item
    return indexed


def batches(items, size):
    return [items[i:i + size] for i in range(0, len(items), size)]
