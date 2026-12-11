"""Pure-stdlib helpers shared by robot Web Workspaces."""

from __future__ import annotations

import http.client
import json
import math
import threading
import time
from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen


def probe_http_json(url: str, *, timeout_s: float = 0.5) -> dict[str, Any] | None:
    """Return parsed JSON object from ``url``, or ``None`` if unreachable."""
    try:
        with urlopen(url, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, URLError, http.client.HTTPException, ValueError):
        return None


def probe_skill_server(url: str, *, timeout_s: float = 0.5) -> dict[str, Any]:
    """Return a compact workspace status payload for a local Skill HTTP server."""
    base = url.rstrip("/")
    payload = probe_http_json(f"{base}/health", timeout_s=timeout_s)
    if payload is not None:
        return {
            "online": True,
            "backend": payload.get("backend"),
            "url": base,
            "error": None,
        }
    return {
        "online": False,
        "backend": None,
        "url": base,
        "error": "Skill server offline",
    }


def _finite_vector(vec: Sequence[float] | None) -> list[float] | None:
    if vec is None:
        return None
    out: list[float] = []
    for item in vec:
        val = float(item)
        if not math.isfinite(val):
            return None
        out.append(round(val, 4))
    return out


class SignalRingBuffer:
    """Thread-safe incremental signal buffer for arbitrary named joint groups."""

    def __init__(
        self,
        groups: Mapping[str, Mapping[str, Any]],
        *,
        maxlen: int = 3600,
    ) -> None:
        if not groups:
            raise ValueError("groups must be a non-empty mapping")
        self._groups: dict[str, dict[str, Any]] = {}
        for group_id, spec in groups.items():
            joints = [str(name) for name in spec["joints"]]
            sources = [str(name) for name in spec.get("sources", ("Measured",))]
            self._groups[str(group_id)] = {
                "label": str(spec.get("label", group_id)),
                "unit": str(spec.get("unit", "rad")),
                "joints": joints,
                "sources": sources,
            }
        self._lock = threading.Lock()
        self._samples: deque[dict[str, Any]] = deque(maxlen=max(1, int(maxlen)))
        self._seq = 0
        self._t0: float | None = None

    def record(
        self,
        values: Mapping[str, Sequence[Sequence[float] | None]],
        *,
        now_s: float | None = None,
    ) -> int:
        """Append one sample mapping ``group_id -> [source0_vec, ...]``."""
        normalized: dict[str, list[list[float] | None]] = {}
        for group_id in self._groups:
            raw_sources = values.get(group_id)
            if raw_sources is None:
                continue
            normalized[group_id] = [_finite_vector(vec) for vec in raw_sources]
        with self._lock:
            stamp = time.monotonic() if now_s is None else float(now_s)
            if self._t0 is None:
                self._t0 = stamp
            t = max(0.0, stamp - self._t0)
            self._seq += 1
            seq = self._seq
            self._samples.append({"seq": seq, "t": round(t, 3), "values": normalized})
            return seq

    def window(self, *, after: int = 0) -> dict[str, Any]:
        """Return incremental samples with ``seq > after`` for ``GET /api/signals``."""
        with self._lock:
            oldest = self._samples[0]["seq"] if self._samples else self._seq
            latest = self._seq
            items = [sample for sample in self._samples if sample["seq"] > after]
        first_group = next(iter(self._groups.values()))
        return {
            "joints": list(first_group["joints"]),
            "groups": {gid: dict(spec) for gid, spec in self._groups.items()},
            "latest": latest,
            "oldest": oldest,
            "samples": items,
        }


__all__ = [
    "SignalRingBuffer",
    "probe_http_json",
    "probe_skill_server",
]
