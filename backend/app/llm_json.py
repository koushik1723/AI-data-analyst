"""Pull a JSON object out of an LLM reply (models sometimes wrap it in ``` fences or prose)."""
import json
import re

_FENCED = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def parse_json_reply(reply: str) -> dict | None:
    """Return the first JSON object in the reply, or None if there is none."""
    candidates = [m.group(1) for m in _FENCED.finditer(reply)]
    start, end = reply.find("{"), reply.rfind("}")
    if start != -1 and end > start:
        candidates.append(reply[start : end + 1])
    for text in candidates:
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None
