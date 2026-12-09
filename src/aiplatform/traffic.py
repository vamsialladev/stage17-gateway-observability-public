"""Traffic control in front of the providers (Stage 17, Part B).

Two controls, both applied inside the gateway span so every refusal is traced:

- ``UserRateLimiter``: a token bucket per (app, end user). One user who loops or a script on one front-desk login
  is refused with 429 and a message; the app's other users keep their share.
- ``AdmissionQueue``: at most ``max_in_flight`` provider calls at once, then a bounded FIFO queue with a maximum
  wait. A request is never dropped in silence: it is served, refused at once with 503 ``queue_full``, or refused
  after the maximum wait with 503 ``queue_timeout``. Both refusals carry ``Retry-After`` and say to retry.

Registered settings for the Part B load test: 16 in flight, queue 32, 2.0 s maximum wait
(prereg/registration-001-targets.md).
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from aiplatform.errors import GatewayError, too_many

QUEUE_FULL = "queue_full"
QUEUE_TIMEOUT = "queue_timeout"
USER_RATE_LIMITED = "user_rate_limited"


@dataclass(frozen=True)
class AdmissionSettings:
    max_in_flight: int = 16
    max_queue: int = 20  # registration 002: R2 (queue 20) beat R1 (queue 32) at 3x peak
    max_wait_s: float = 2.0
    retry_after_s: int = 1

    def __post_init__(self) -> None:
        if self.max_in_flight < 1 or self.max_queue < 0 or self.max_wait_s <= 0 or self.retry_after_s < 1:
            raise ValueError("admission settings must be positive (queue may be 0)")


@dataclass
class AdmissionStats:
    admitted: int = 0
    queued: int = 0
    rejected_full: int = 0
    rejected_timeout: int = 0
    max_wait_s: float = 0.0
    in_flight: int = 0
    waiting: int = 0


class AdmissionQueue:
    """A counting gate with a bounded FIFO queue. Thread-safe; the gateway's sync handlers run in a thread pool."""

    def __init__(self, settings: AdmissionSettings, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.settings = settings
        self._now = monotonic
        self._cond = threading.Condition()
        self._in_flight = 0
        self._waiters: deque[object] = deque()
        self._stats = AdmissionStats()

    def _refuse(self, code: str, message: str) -> GatewayError:
        return GatewayError(503, code, message, self.settings.retry_after_s)

    @contextmanager
    def slot(self) -> Iterator[float]:
        """Hold one in-flight slot for the duration of the block. Yields the seconds spent queued."""
        started = self._now()
        waited = 0.0
        with self._cond:
            if self._in_flight < self.settings.max_in_flight and not self._waiters:
                self._in_flight += 1
                self._stats.admitted += 1
            else:
                if len(self._waiters) >= self.settings.max_queue:
                    self._stats.rejected_full += 1
                    raise self._refuse(
                        QUEUE_FULL,
                        f"The gateway is at capacity. Nothing was processed; please retry in "
                        f"{self.settings.retry_after_s} s.",
                    )
                ticket = object()
                self._waiters.append(ticket)
                self._stats.queued += 1
                try:
                    while True:
                        # The deadline is checked on every wake-up, including the one that finds a free slot:
                        # a waiter woken late is refused, never admitted past the maximum wait (registration 002).
                        waited = self._now() - started
                        if waited > self.settings.max_wait_s:
                            self._stats.rejected_timeout += 1
                            raise self._refuse(
                                QUEUE_TIMEOUT,
                                f"The gateway was too busy to start this request within "
                                f"{self.settings.max_wait_s:g} s. Nothing was processed; please retry in "
                                f"{self.settings.retry_after_s} s.",
                            )
                        if self._waiters[0] is ticket and self._in_flight < self.settings.max_in_flight:
                            break
                        self._cond.wait(self.settings.max_wait_s - waited)
                finally:
                    self._waiters.remove(ticket)
                    self._cond.notify_all()  # the next ticket may now be first in line
                self._in_flight += 1
                self._stats.admitted += 1
            self._stats.max_wait_s = max(self._stats.max_wait_s, waited)
        try:
            yield waited
        finally:
            with self._cond:
                self._in_flight -= 1
                self._cond.notify_all()

    def stats(self) -> AdmissionStats:
        with self._cond:
            return AdmissionStats(
                admitted=self._stats.admitted,
                queued=self._stats.queued,
                rejected_full=self._stats.rejected_full,
                rejected_timeout=self._stats.rejected_timeout,
                max_wait_s=self._stats.max_wait_s,
                in_flight=self._in_flight,
                waiting=len(self._waiters),
            )


@dataclass(frozen=True)
class UserLimit:
    per_minute: int = 30
    burst: int = 10

    def __post_init__(self) -> None:
        if self.per_minute < 1 or self.burst < 1:
            raise ValueError("per-user limits must be at least 1")


class UserRateLimiter:
    """A token bucket per (app, end user): ``burst`` requests at once, refilled at ``per_minute``.

    The end user is an opaque ID the app sends (``X-End-User``). A request without one is not limited here; the
    app's own requests-per-minute quota still applies."""

    def __init__(self, limit: UserLimit, monotonic: Callable[[], float] = time.monotonic, max_users: int = 50_000):
        self.limit = limit
        self._now = monotonic
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}
        self._max_users = max_users
        self.refused = 0

    def check(self, app: str, user: str | None) -> None:
        if not user:
            return
        now = self._now()
        rate = self.limit.per_minute / 60.0
        with self._lock:
            tokens, last = self._buckets.get((app, user), (float(self.limit.burst), now))
            tokens = min(float(self.limit.burst), tokens + (now - last) * rate)
            if tokens < 1.0:
                self.refused += 1
                self._buckets[(app, user)] = (tokens, now)
                wait = max(1, math.ceil((1.0 - tokens) / rate))
                raise too_many(
                    USER_RATE_LIMITED,
                    f"This user is sending requests faster than {self.limit.per_minute} per minute. "
                    f"Other users are not affected. Please retry in {wait} s.",
                    wait,
                )
            self._buckets[(app, user)] = (tokens - 1.0, now)
            if len(self._buckets) > self._max_users:  # forget the idlest users first; memory stays bounded
                for key, _ in sorted(self._buckets.items(), key=lambda item: item[1][1])[: self._max_users // 10]:
                    del self._buckets[key]
