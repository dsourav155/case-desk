"""How often someone may call. Counted in memory, which works because there is one process."""

import math
import time
from collections import deque
from collections.abc import Callable


class RateLimit:
    """At most `limit` requests in any stretch of `seconds`, for each key."""

    def __init__(
        self, limit: int, seconds: float, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._limit = limit
        self._seconds = seconds
        self._clock = clock
        self._taken: dict[str, deque[float]] = {}
        self._next_clean_up = clock() + seconds

    def __len__(self) -> int:
        return len(self._taken)

    def take(self, key: str) -> int | None:
        """None if the request may go ahead, else the whole seconds to wait."""
        now = self._clock()
        if now >= self._next_clean_up:
            self._forget_old(now)
        taken = self._taken.setdefault(key, deque())
        while taken and taken[0] <= now - self._seconds:
            taken.popleft()
        if len(taken) >= self._limit:
            return math.ceil(taken[0] + self._seconds - now)
        taken.append(now)
        return None

    def _forget_old(self, now: float) -> None:
        self._taken = {k: t for k, t in self._taken.items() if t[-1] > now - self._seconds}
        self._next_clean_up = now + self._seconds
