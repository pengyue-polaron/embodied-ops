"""Hardware-independent inference endpoint contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

VALID_INFERENCE_PROTOCOLS = frozenset({"http", "https", "ws", "wss"})


@dataclass(frozen=True, slots=True)
class InferenceEndpoint:
    """Resolved inference service endpoint with explicit protocol and model identity."""

    url: str
    protocol: str
    model_id: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.url, str) or not self.url.strip():
            raise ValueError("endpoint url must be non-empty text")
        if self.protocol not in VALID_INFERENCE_PROTOCOLS:
            valid = ", ".join(sorted(VALID_INFERENCE_PROTOCOLS))
            raise ValueError(f"unsupported protocol {self.protocol!r}; expected one of: {valid}")
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise ValueError("endpoint model_id must be non-empty text")

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "protocol": self.protocol,
            "model_id": self.model_id,
            "metadata": dict(self.metadata),
        }
