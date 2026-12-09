"""Alerts the operations team sees (Stage 17, Part B). One alert per app, kind and UTC day: a budget that stays
over its line all afternoon raises one alert, not one per request.

Kept in memory and written to the ``aiplatform.alerts`` logger at WARNING. Paging someone (email, chat, an
on-call tool) is Roadmap: the log line is where a real deployment's alert rule would hook in.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

LOG = logging.getLogger("aiplatform.alerts")

BUDGET_DOWNGRADE = "budget_downgrade"
BUDGET_BLOCK = "budget_block"
QUEUE_PRESSURE = "queue_pressure"


@dataclass(frozen=True)
class Alert:
    app: str
    kind: str
    day: str
    at: str
    message: str


class AlertSink:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._alerts: list[Alert] = []
        self._seen: set[tuple[str, str, str]] = set()
        self.suppressed = 0

    def raise_once(self, app: str, kind: str, day: str, at: str, message: str) -> bool:
        """Record the alert unless this app already had one of this kind today. True if it was recorded."""
        key = (app, kind, day)
        with self._lock:
            if key in self._seen:
                self.suppressed += 1
                return False
            self._seen.add(key)
            self._alerts.append(Alert(app, kind, day, at, message))
        LOG.warning("ALERT %s app=%s day=%s: %s", kind, app, day, message)
        return True

    def all(self) -> list[Alert]:
        with self._lock:
            return list(self._alerts)
