"""Small in-process sliding-window limiter.

Good enough for a single worker. With several workers or hosts, move this to a
shared store (e.g. Redis) so limits apply across processes.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float):
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests, please try again later"
                )
            hits.append(now)

    def undo(self, key: str) -> None:
        """Gives back the latest hit, when what it counted didn't happen."""
        with self._lock:
            if self._hits[key]:
                self._hits[key].pop()

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# Setting up / replacing a receiving account: 5 per user per 10 minutes
receiving_account_write_limiter = RateLimiter(limit=5, window_seconds=600)

# Starting a contribution checkout: 10 per user per 10 minutes
contribution_create_limiter = RateLimiter(limit=10, window_seconds=600)

# Reading a product link: 30 per user per 10 minutes
link_preview_limiter = RateLimiter(limit=30, window_seconds=600)

# Invitation emails: 20 a day per person inviting, one a day to the same address,
# and 50 a day in total (Gmail limits how much an account can send)
invitation_email_limiter = RateLimiter(limit=20, window_seconds=86400)
invitation_email_repeat_limiter = RateLimiter(limit=1, window_seconds=86400)
invitation_email_site_limiter = RateLimiter(limit=50, window_seconds=86400)
