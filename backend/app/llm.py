"""Single entry point for LLM calls. Everything goes through LiteLLM (the LLM gateway),
so routing, fallbacks and cost tracking can be added here without touching agents."""
import logging
import re
import time

import litellm

from app.config import LLM_API_KEY, LLM_FALLBACK_MODEL, LLM_MODEL

log = logging.getLogger("analyst.llm")

RATE_LIMIT_RETRIES = 3
MAX_RATE_LIMIT_WAIT = 30.0  # seconds; longer waits mean a daily quota, so give up
_RETRY_HINT = re.compile(r"try again in\s+(?:(\d+)m)?([\d.]+)s", re.IGNORECASE)


class LLMError(RuntimeError):
    pass


class RateLimitedError(LLMError):
    """The provider's rate limit or quota blocked the call (even after waiting)."""


def _rate_limit_wait(error: Exception) -> float:
    """Seconds the provider asked us to wait (Groq: 'Please try again in 1m3.5s')."""
    match = _RETRY_HINT.search(str(error))
    if not match:
        return 10.0
    return int(match.group(1) or 0) * 60 + float(match.group(2)) + 0.5


def _complete_with(model: str, system: str, messages: list[dict], max_tokens: int) -> str:
    """One model, with waiting on short rate-limit hints. Raises RateLimitedError when the
    limit won't clear soon (a long wait means a daily quota) or retries run out."""
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            response = litellm.completion(
                model=model,
                messages=[{"role": "system", "content": system}, *messages],
                max_tokens=max_tokens,
                api_key=LLM_API_KEY,
                num_retries=1,  # quick retry for transient connection errors
            )
            break
        except litellm.RateLimitError as e:
            wait = _rate_limit_wait(e)
            if attempt == RATE_LIMIT_RETRIES or wait > MAX_RATE_LIMIT_WAIT:
                raise RateLimitedError(f"LLM rate limit ({model}): {e}") from e
            log.warning("rate limited, waiting %.1fs (attempt %d)", wait, attempt + 1)
            time.sleep(wait)
        except Exception as e:  # LiteLLM wraps provider errors in its own exception types
            raise LLMError(f"LLM call failed: {e}") from e

    choice = response.choices[0]
    if choice.finish_reason not in ("stop", "end_turn", None):
        raise LLMError(f"LLM stopped early: {choice.finish_reason}")
    return choice.message.content or ""


def complete(system: str, messages: list[dict], max_tokens: int = 4000) -> str:
    """Send a chat to the configured model and return the reply text.

    LLM_MODEL is a LiteLLM model string "<provider>/<model>", e.g.
    "groq/openai/gpt-oss-120b" or "anthropic/claude-opus-5-5", so switching
    provider is a .env change only.

    Rate limits: waits as long as the provider asks (up to MAX_RATE_LIMIT_WAIT) and retries.
    If the main model stays rate limited, LLM_FALLBACK_MODEL (if set) answers instead.
    """
    if not LLM_API_KEY:
        raise LLMError("LLM_API_KEY is not set in .env")
    try:
        return _complete_with(LLM_MODEL, system, messages, max_tokens)
    except RateLimitedError as primary:
        if not LLM_FALLBACK_MODEL or LLM_FALLBACK_MODEL == LLM_MODEL:
            raise
        log.warning("%s is rate limited; using fallback %s", LLM_MODEL, LLM_FALLBACK_MODEL)
        try:
            return _complete_with(LLM_FALLBACK_MODEL, system, messages, max_tokens)
        except RateLimitedError as fallback:
            raise RateLimitedError(f"{primary} | fallback: {fallback}") from fallback
