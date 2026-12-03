"""Per-user sliding-window rate limit.

In-memory, so it is per process: fine for one API server. With several servers you would
keep the counters in Redis (or let an API gateway in front do it).
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, HTTPException, status

from app.config import RATE_LIMIT_PER_MINUTE
from app.security import User, current_user


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> float | None:
        """Record a hit. Returns None if allowed, else seconds until the next slot frees."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return hits[0] + self.window - now
            hits.append(now)
            return None


chat_limiter = SlidingWindowLimiter(RATE_LIMIT_PER_MINUTE)


def rate_limited_user(user: User = Depends(current_user)) -> User:
    retry_after = chat_limiter.check(user.username)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit: {chat_limiter.limit} questions per minute",
            headers={"Retry-After": str(max(1, round(retry_after)))},
        )
    return user
