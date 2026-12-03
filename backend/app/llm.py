"""Single entry point for LLM calls. Everything goes through LiteLLM (the LLM gateway),
so routing, fallbacks and cost tracking can be added here without touching agents."""
import logging
import re
import time

import litellm

from app.config import LLM_API_KEY, LLM_MODEL

log = logging.getLogger("analyst.llm")

RATE_LIMIT_RETRIES = 3
MAX_RATE_LIMIT_WAIT = 30.0  # seconds; longer waits mean a daily quota, so give up
_RETRY_HINT = re.compile(r"try again in\s+(?:(\d+)m)?([\d.]+)s", re.IGNORECASE)


class LLMError(RuntimeError):
    pass


def _rate_limit_wait(error: Exception) -> float:
    """Seconds the provider asked us to wait (Groq: 'Please try again in 1m3.5s')."""
    match = _RETRY_HINT.search(str(error))
    if not match:
        return 10.0
    return int(match.group(1) or 0) * 60 + float(match.group(2)) + 0.5


def complete(system: str, messages: list[dict], max_tokens: int = 4000) -> str:
    """Send a chat to the configured model and return the reply text.

    LLM_MODEL is a LiteLLM model string "<provider>/<model>", e.g.
    "groq/openai/gpt-oss-120b" or "anthropic/claude-opus-5-5", so switching
    provider is a .env change only.

    Rate limits: waits as long as the provider asks (up to MAX_RATE_LIMIT_WAIT) and retries.
    """
    if not LLM_API_KEY:
        raise LLMError("LLM_API_KEY is not set in .env")

    for attempt in range(RATE_LIMIT_RETRIES + 1):
        try:
            response = litellm.completion(
                model=LLM_MODEL,
                messages=[{"role": "system", "content": system}, *messages],
                max_tokens=max_tokens,
                api_key=LLM_API_KEY,
                num_retries=1,  # quick retry for transient connection errors
            )
            break
        except litellm.RateLimitError as e:
            wait = _rate_limit_wait(e)
            if attempt == RATE_LIMIT_RETRIES or wait > MAX_RATE_LIMIT_WAIT:
                raise LLMError(f"LLM rate limit: {e}") from e
            log.warning("rate limited, waiting %.1fs (attempt %d)", wait, attempt + 1)
            time.sleep(wait)
        except Exception as e:  # LiteLLM wraps provider errors in its own exception types
            raise LLMError(f"LLM call failed: {e}") from e

    choice = response.choices[0]
    if choice.finish_reason not in ("stop", "end_turn", None):
        raise LLMError(f"LLM stopped early: {choice.finish_reason}")
    return choice.message.content or ""
