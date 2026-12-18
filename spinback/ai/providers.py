"""Which AI service answers tickets: Anthropic, or a free OpenAI-compatible one (Groq, Google Gemini).

Pick one in Railway Variables. The first key found wins, free services first:

    GROQ_API_KEY      free at console.groq.com           (fast; text only)
    GEMINI_API_KEY    free at aistudio.google.com        (reads screenshots)
    AI_API_KEY + AI_BASE_URL   any other OpenAI-compatible service
    ANTHROPIC_API_KEY paid, console.anthropic.com        (best quality)

AI_PROVIDER (groq, gemini, custom or anthropic) forces one when several keys are set, and AI_MODEL
overrides the provider's default model.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import aiohttp

log = logging.getLogger("spinback-ai")

TIMEOUT_SECONDS = 45.0
MAX_IMAGE_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class Provider:
    key: str  # groq, gemini, custom, anthropic
    name: str
    key_env: str
    default_model: str
    base_url: str = ""
    vision: bool = False
    free: bool = False
    console: str = ""
    key_prefix: str = ""


PROVIDERS: dict[str, Provider] = {
    "groq": Provider(
        "groq",
        "Groq",
        "GROQ_API_KEY",
        "openai/gpt-oss-120b",
        "https://api.groq.com/openai/v1",
        vision=False,
        free=True,
        console="console.groq.com",
        key_prefix="gsk_",
    ),
    "gemini": Provider(
        "gemini",
        "Google Gemini",
        "GEMINI_API_KEY",
        "gemini-2.5-flash",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        vision=True,
        free=True,
        console="aistudio.google.com",
    ),
    "custom": Provider("custom", "OpenAI-compatible service", "AI_API_KEY", "", vision=False),
    "anthropic": Provider(
        "anthropic", "Anthropic", "ANTHROPIC_API_KEY", "claude-opus-5-5", console="console.anthropic.com"
    ),
}
AUTO_ORDER = ("groq", "gemini", "custom", "anthropic")


def clean_key(value: str, provider: Provider | None = None) -> str:
    """Undo common paste mistakes: spaces, quotes, a "Bearer " prefix or the variable's own name."""
    key = str(value or "").strip().strip("'\"").strip()
    if provider and key.upper().startswith(provider.key_env + "="):
        key = key[len(provider.key_env) + 1 :].strip().strip("'\"").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return "".join(key.split())


def key_problem(provider: Provider, key: str) -> str | None:
    """A plain-words warning when the key cannot be right, before any request is made."""
    if not key:
        return f"{provider.key_env} is empty. Paste your key into it in Railway Variables."
    if provider.key_prefix and not key.startswith(provider.key_prefix):
        return (
            f"{provider.key_env} doesn't look like a {provider.name} key ({provider.name} keys start with "
            f"`{provider.key_prefix}`). Copy a new key from {provider.console} into Railway Variables."
        )
    return None


def _has_key(provider: Provider, env: Mapping[str, str]) -> bool:
    if not str(env.get(provider.key_env, "")).strip():
        return False
    return provider.key != "custom" or bool(str(env.get("AI_BASE_URL", "")).strip())


def choose_provider(env: Mapping[str, str] | None = None) -> Provider | None:
    """The provider to use: AI_PROVIDER if set and it has a key, else the first one with a key."""
    env = os.environ if env is None else env
    wanted = str(env.get("AI_PROVIDER", "")).strip().lower()
    if wanted in PROVIDERS:
        provider = PROVIDERS[wanted]
        return provider if _has_key(provider, env) else None
    return next((PROVIDERS[k] for k in AUTO_ORDER if _has_key(PROVIDERS[k], env)), None)


def choose_model(provider: Provider | None, env: Mapping[str, str] | None = None) -> str:
    """AI_MODEL when it suits the provider; a Claude model name is ignored by the free services."""
    env = os.environ if env is None else env
    wanted = str(env.get("AI_MODEL", "")).strip()
    if provider is None:
        return wanted or PROVIDERS["anthropic"].default_model
    if wanted and (provider.key == "anthropic") == wanted.startswith("claude"):
        return wanted
    if wanted and provider.key == "custom":
        return wanted
    if wanted:
        log.warning("Ignoring AI_MODEL=%s: it is not a %s model", wanted, provider.name)
    return provider.default_model


def base_url(provider: Provider, env: Mapping[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    if provider.key == "custom":
        return str(env.get("AI_BASE_URL", "")).strip().rstrip("/")
    return provider.base_url


JSON_INSTRUCTION = (
    "\n\nAnswer with only a JSON object, no other text, in exactly this shape: "
    '{"reply": "message to the player", "needs_staff": true or false, '
    '"staff_summary": "one or two lines for staff, or empty", '
    '"suggested_priority": "low" or "normal" or "high" or "urgent", "mocking_bot": true or false, '
    '"unknown_question": "a server question you could not answer, or empty", '
    '"action": "none" or "close_ticket" or "unlink_account" or "add_teammate" or "send_transcript"}'
)


def explain_provider_error(provider: Provider, status: int, message: str) -> str:
    """What the server owner should do about an error from a free/OpenAI-compatible provider."""
    if status == 401:
        where = f" at {provider.console} → API Keys" if provider.console else ""
        return (
            f"{provider.name} says the API key is wrong or was deleted. Make a new key{where} and paste it into "
            f"{provider.key_env} in Railway Variables."
        )
    if status == 403:
        return f"{provider.name} refused the request (403): {message[:200]}"
    if status == 404:
        return (
            f"{provider.name} no longer offers that model and no replacement could be found. "
            "Remove AI_MODEL in Railway to use the default."
        )
    if status == 429:
        plan = "free " if provider.free else ""
        return (
            f"The {plan}{provider.name} limit is used up for now (the backup models were busy too). "
            "Replies resume within a minute or so."
        )
    if status >= 500:
        return f"{provider.name} is having problems right now. Replies resume when it recovers."
    return f"{provider.name} error {status}: {message[:200]}"


# Models to try, best first, when the chosen one is gone. Providers retire models often (Groq retired
# llama-3.3-70b-versatile in August 2026), so the bot asks the provider what it has instead of failing.
PREFERRED_MODELS = {
    "groq": (
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "moonshotai/kimi-k2-instruct",
        "meta-llama/llama-4-maverick-17b-128e-instruct",
        "meta-llama/llama-4-scout-17b-16e-instruct",
        "llama-3.1-8b-instant",
    ),
    "gemini": ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"),
}
NOT_CHAT = ("whisper", "tts", "guard", "embed", "orpheus", "playai", "distil", "compound", "safeguard")


def pick_model(provider_key: str, available: list[str], current: str = "") -> str | None:
    """The best chat model the provider still offers, other than the one that just failed."""
    usable = [m for m in available if m != current and not any(word in m.lower() for word in NOT_CHAT)]
    for wanted in PREFERRED_MODELS.get(provider_key, ()):
        for model in usable:
            if model == wanted or model.endswith("/" + wanted):
                return model
    return usable[0] if usable else None


async def list_models(api_key: str, url: str, session: aiohttp.ClientSession | None = None) -> list[str]:
    """Model IDs the OpenAI-compatible service offers to this key (empty when it can't say)."""
    owned = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
    try:
        async with session.get(f"{url}/models", headers={"Authorization": f"Bearer {api_key}"}) as response:
            if response.status != 200:
                return []
            data = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return []
    finally:
        if owned:
            await session.close()
    items = data.get("data") if isinstance(data, dict) else None
    models = []
    for item in items or []:
        if isinstance(item, dict) and item.get("id") and item.get("active", True) is not False:
            models.append(str(item["id"]).removeprefix("models/"))
    return models


class ProviderError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


async def _image_data_url(session: aiohttp.ClientSession, url: str) -> str | None:
    """Download a screenshot and inline it: not every service can fetch Discord's links itself."""
    try:
        async with session.get(url) as response:
            if response.status != 200:
                return None
            kind = response.headers.get("Content-Type", "image/png").split(";")[0]
            data = await response.content.read(MAX_IMAGE_BYTES + 1)
    except (aiohttp.ClientError, TimeoutError):
        return None
    if len(data) > MAX_IMAGE_BYTES or not kind.startswith("image/"):
        return None
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def json_mode_failed(status: int, message: str) -> bool:
    """The service's JSON mode rejected the model's answer (Groq: 400 "Failed to generate JSON")."""
    text = str(message or "").lower()
    return status == 400 and ("failed to generate json" in text or "json_validate_failed" in text)


async def chat(
    provider: Provider,
    *,
    api_key: str,
    model: str,
    system: str,
    prompt: str,
    images: list[str],
    structured: bool,
    url: str,
    session: aiohttp.ClientSession | None = None,
    json_mode: bool = True,
) -> str:
    """One chat completion from an OpenAI-compatible service. Raises ProviderError on an HTTP error.

    `json_mode=False` still asks for JSON in the prompt but lets the model answer as plain text: the way back
    when the service's strict JSON mode refuses an answer ("Failed to generate JSON").
    """
    owned = session is None
    session = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS))
    try:
        content: list[dict[str, Any]] = []
        if provider.vision:
            for image in images:
                inline = await _image_data_url(session, image)
                if inline:
                    content.append({"type": "image_url", "image_url": {"url": inline}})
        content.append({"type": "text", "text": prompt})
        body: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system + (JSON_INSTRUCTION if structured else "")},
                {"role": "user", "content": content if len(content) > 1 else prompt},
            ],
            # Groq counts max_tokens against the per-minute limit before answering, so ask only for what a
            # ticket reply (with a little reasoning) needs.
            "max_tokens": 2000 if structured else 1200,
            "temperature": 0.3,
        }
        if model.startswith("openai/gpt-oss"):
            # A reasoning model. Player replies (structured) get a little more thinking for a better
            # answer; summaries and drafts stay quick. Groq answers either in a few seconds.
            body["reasoning_effort"] = "medium" if structured else "low"
        if structured and json_mode:
            body["response_format"] = {"type": "json_object"}
        async with session.post(
            f"{url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            data=json.dumps(body),
        ) as response:
            text = await response.text()
            if response.status >= 400:
                try:
                    detail = json.loads(text).get("error", {})
                    message = detail.get("message", text) if isinstance(detail, dict) else str(detail)
                except (ValueError, AttributeError):
                    message = text
                raise ProviderError(response.status, str(message)[:500])
            data = json.loads(text)
        choice = (data.get("choices") or [{}])[0]
        return str((choice.get("message") or {}).get("content") or "")
    finally:
        if owned:
            await session.close()
