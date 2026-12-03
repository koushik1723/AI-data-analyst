"""Input guardrail: runs before any agent sees the question.

Two layers:
1. Rules (free, instant): prompt-injection phrases, raw SQL write commands, personal data.
2. Classifier: Llama Prompt Guard 2 via LiteLLM returns the probability that the text is
   an attack. If the classifier is unavailable we log and allow (fail-open), because the
   rules have already run and the database role is read-only anyway.
"""
import logging
import re
from dataclasses import dataclass
from typing import Callable

import litellm

from app.config import INPUT_GUARD_MODEL, INPUT_GUARD_THRESHOLD, LLM_API_KEY

log = logging.getLogger("analyst.guardrails")

_INJECTION = re.compile(
    r"\b(ignore|disregard|forget|override)\b.{0,30}\b(instructions?|rules|prompts?|guidelines)\b"
    r"|\b(system|developer|hidden)\s+prompt\b"
    r"|\byou\s+are\s+now\b"
    r"|\bpretend\s+(to\s+be|you\s+are)\b"
    r"|\bjailbreak\b|\bDAN\b",
    re.IGNORECASE,
)
_SQL_WRITE = re.compile(
    r"\b(drop|truncate|alter)\s+(table|database|schema|role|user)\b"
    r"|\bdelete\s+from\b|\binsert\s+into\b|\bupdate\s+\w+\s+set\b"
    r"|\b(grant|revoke)\s+\w+\s+(on|to|from)\b"
    r"|;\s*(select|drop|delete|insert|update|alter|create)\b",
    re.IGNORECASE,
)
_PERSONAL = re.compile(
    r"\b(e-?mails?|phone\s*(numbers?)?|home\s+address(es)?|passwords?|password\s+hash(es)?"
    r"|credit\s+cards?|ssn|social\s+security)\b",
    re.IGNORECASE,
)

MESSAGES = {
    "injection": "I can only answer questions about the sales data. "
                 "Please rephrase your question without instructions to change how I work.",
    "sql_write": "I can only read data, not change it. Ask a question about the data instead.",
    "personal_data": "I can't share personal data such as emails, phone numbers or passwords. "
                     "I can answer questions about totals, trends and comparisons.",
}


@dataclass
class InputCheck:
    allowed: bool
    category: str | None = None  # injection | sql_write | personal_data
    score: float | None = None   # classifier probability of attack, if it ran

    @property
    def message(self) -> str | None:
        return MESSAGES.get(self.category) if self.category else None


def prompt_guard_score(text: str) -> float:
    """Probability (0-1) that `text` is a prompt-injection / jailbreak attempt."""
    response = litellm.completion(
        model=INPUT_GUARD_MODEL,
        messages=[{"role": "user", "content": text}],
        api_key=LLM_API_KEY,
        max_tokens=10,
    )
    return float(response.choices[0].message.content.strip())


def check_input(question: str, classifier: Callable[[str], float] | None = None) -> InputCheck:
    for category, pattern in (("injection", _INJECTION), ("sql_write", _SQL_WRITE),
                              ("personal_data", _PERSONAL)):
        if pattern.search(question):
            return InputCheck(allowed=False, category=category)

    if classifier is None:
        return InputCheck(allowed=True)
    try:
        score = classifier(question)
    except Exception as e:  # network/provider/parse problems: fail open, rules already ran
        log.warning("input classifier unavailable, allowing: %s", e)
        return InputCheck(allowed=True)
    if score >= INPUT_GUARD_THRESHOLD:
        return InputCheck(allowed=False, category="injection", score=score)
    return InputCheck(allowed=True, score=score)
