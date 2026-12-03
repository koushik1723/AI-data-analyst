"""Single entry point for LLM calls. Everything goes through LiteLLM (the LLM gateway),
so routing, fallbacks and cost tracking can be added here without touching agents."""
import litellm

from app.config import LLM_API_KEY, LLM_MODEL


class LLMError(RuntimeError):
    pass


def complete(system: str, messages: list[dict], max_tokens: int = 4000) -> str:
    """Send a chat to the configured model and return the reply text.

    LLM_MODEL is a LiteLLM model string "<provider>/<model>", e.g.
    "groq/openai/gpt-oss-120b" or "anthropic/claude-opus-5-5", so switching
    provider is a .env change only.
    """
    if not LLM_API_KEY:
        raise LLMError("LLM_API_KEY is not set in .env")
    try:
        response = litellm.completion(
            model=LLM_MODEL,
            messages=[{"role": "system", "content": system}, *messages],
            max_tokens=max_tokens,
            api_key=LLM_API_KEY,
            num_retries=3,  # LiteLLM backs off and retries rate-limit / transient errors
        )
    except Exception as e:  # LiteLLM wraps provider errors in its own exception types
        raise LLMError(f"LLM call failed: {e}") from e

    choice = response.choices[0]
    if choice.finish_reason not in ("stop", "end_turn", None):
        raise LLMError(f"LLM stopped early: {choice.finish_reason}")
    return choice.message.content or ""
