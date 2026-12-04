"""Counters shared by the diagnostics view and `bench`."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


@dataclass
class Metrics:
    frames_sent: int = 0
    frames_received: int = 0
    frames_bad: int = 0
    chunks_retransmitted: int = 0
    retries: int = 0  # retransmission rounds
    messages_sent: int = 0  # handed to a link at least once
    messages_delivered: int = 0  # DELIVERED ack received
    messages_failed: int = 0  # gave up on a link (left in outbox)
    messages_received: int = 0
    duplicates_dropped: int = 0
    replays_rejected: int = 0
    auth_failures: int = 0
    transport_switches: int = 0
    latencies_ms: list[float] = field(default_factory=list)  # send -> DELIVERED

    def record_latency(self, ms: float) -> None:
        self.latencies_ms.append(ms)
        if len(self.latencies_ms) > 20000:
            del self.latencies_ms[:10000]

    def snapshot(self) -> dict[str, Any]:
        d = asdict(self)
        lat = d.pop("latencies_ms")
        attempted = self.messages_delivered + self.messages_failed
        d["delivery_rate"] = self.messages_delivered / attempted if attempted else None
        d["latency_avg_ms"] = sum(lat) / len(lat) if lat else None
        for p in (50, 95, 99):
            d[f"latency_p{p}_ms"] = percentile(lat, p)
        return d
