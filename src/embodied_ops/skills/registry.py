"""Single-source-of-truth skill registry for HTTP and MCP adapters."""

from __future__ import annotations

import copy
import math
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .execution import (
    CancellationToken,
    SkillBusyError,
    SkillCancelledError,
    SkillClosedError,
    SkillExecutionGate,
)

SkillAccess = Literal["read", "mutate", "control"]


def validate_finite_json(value: Any, label: str = "payload") -> Any:
    """Reject NaN/Infinity values anywhere in a JSON-compatible structure."""
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{label} contains non-finite float: {value!r}")
        return value
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{label} keys must be strings")
            validate_finite_json(item, f"{label}.{key}")
        return value
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            validate_finite_json(item, f"{label}[{idx}]")
        return value
    return value


@dataclass(frozen=True, slots=True)
class SkillSpec:
    """Declarative specification for one robot skill exposed via HTTP and MCP."""

    name: str
    description: str
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}}
    )
    access: SkillAccess = "read"
    mcp_name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("skill name must be non-empty text")
        if not isinstance(self.description, str) or not self.description.strip():
            raise ValueError(f"skill {self.name!r} requires a non-empty description")
        if self.access not in ("read", "mutate", "control"):
            raise ValueError(f"unsupported skill access level: {self.access!r}")
        if not isinstance(self.input_schema, dict):
            raise ValueError(f"skill {self.name!r} input_schema must be a dict")
        object.__setattr__(self, "input_schema", copy.deepcopy(self.input_schema))

    @property
    def resolved_mcp_name(self) -> str:
        return self.mcp_name or f"robot_{self.name}"

    def to_catalog_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mcp_name": self.resolved_mcp_name,
            "description": self.description,
            "access": self.access,
            "input_schema": copy.deepcopy(self.input_schema),
        }

    def to_mcp_tool(self) -> dict[str, Any]:
        return {
            "name": self.resolved_mcp_name,
            "description": self.description,
            "inputSchema": copy.deepcopy(self.input_schema),
        }


@dataclass(frozen=True, slots=True)
class SkillContext:
    """Invocation context passed to every registered skill handler."""

    invocation_id: str
    skill_name: str
    token: CancellationToken
    caller: str = "local"


@dataclass(frozen=True, slots=True)
class SkillResult:
    """Normalized outcome returned by ``SkillRegistry.invoke``."""

    ok: bool
    payload: dict[str, Any]
    status_code: int = 200

    def to_dict(self) -> dict[str, Any]:
        out = dict(self.payload)
        out.setdefault("ok", self.ok)
        return out


SkillParser = Callable[[dict[str, Any]], dict[str, Any]]
SkillHandler = Callable[[dict[str, Any], SkillContext], dict[str, Any] | SkillResult]


@dataclass(frozen=True, slots=True)
class _RegisteredSkill:
    spec: SkillSpec
    handler: SkillHandler
    parser: SkillParser | None = None


class SkillRegistry:
    """Unified catalog, strict validation, gate admission, and dispatch table."""

    def __init__(
        self,
        *,
        robot_id: str,
        gate: SkillExecutionGate | None = None,
        on_stop: Callable[[str], dict[str, Any] | None] | None = None,
    ) -> None:
        if not isinstance(robot_id, str) or not robot_id.strip():
            raise ValueError("robot_id must be non-empty text")
        self.robot_id = robot_id.strip()
        self.gate = gate or SkillExecutionGate()
        self._on_stop = on_stop
        self._reg_lock = threading.RLock()
        self._frozen = False
        self._skills: dict[str, _RegisteredSkill] = {}
        self._namespace: dict[str, str] = {}

    def freeze(self) -> None:
        """Disallow further registration once transports start."""
        with self._reg_lock:
            self._frozen = True

    def register(
        self,
        spec: SkillSpec,
        handler: SkillHandler,
        *,
        parser: SkillParser | None = None,
    ) -> None:
        with self._reg_lock:
            if self._frozen:
                raise RuntimeError("cannot register skills after registry is frozen")
            names = {spec.name, spec.resolved_mcp_name}
            for candidate in names:
                if candidate in self._namespace:
                    raise ValueError(
                        f"skill identifier {candidate!r} collides with existing skill "
                        f"{self._namespace[candidate]!r}"
                    )
            self._skills[spec.name] = _RegisteredSkill(spec=spec, handler=handler, parser=parser)
            for candidate in names:
                self._namespace[candidate] = spec.name

    def resolve_name(self, name_or_mcp: str) -> str:
        with self._reg_lock:
            if name_or_mcp in self._namespace:
                return self._namespace[name_or_mcp]
        raise KeyError(f"unknown skill {name_or_mcp!r}")

    def spec(self, name_or_mcp: str) -> SkillSpec:
        with self._reg_lock:
            return self._skills[self.resolve_name(name_or_mcp)].spec

    def catalog(self) -> dict[str, Any]:
        with self._reg_lock:
            specs = [entry.spec.to_catalog_dict() for entry in self._skills.values()]
        return {
            "robot_id": self.robot_id,
            "gate": self.gate.snapshot(),
            "skills": specs,
        }

    def mcp_tools(self) -> list[dict[str, Any]]:
        with self._reg_lock:
            return [entry.spec.to_mcp_tool() for entry in self._skills.values()]

    def request_stop(self, reason: str = "stop_requested") -> SkillResult:
        """Gate-owned stop path that never blocks on mutating invocations."""
        outcome = self.gate.cancel_active(reason)
        payload: dict[str, Any] = {"ok": True, "reason": "STOP_SIGNALLED", **outcome.to_dict()}
        if self._on_stop is not None:
            try:
                extra = self._on_stop(reason)
                if isinstance(extra, dict):
                    validate_finite_json(extra, "stop_hook")
                    payload.update(extra)
            except Exception as exc:  # noqa: BLE001
                return SkillResult(
                    ok=False,
                    payload={**payload, "ok": False, "hook_error": str(exc)},
                    status_code=500,
                )
        return SkillResult(ok=True, payload=payload, status_code=200)

    def invoke(
        self,
        name_or_mcp: str,
        arguments: dict[str, Any] | None = None,
        *,
        caller: str = "local",
        expected_stop_generation: int | None = None,
    ) -> SkillResult:
        with self._reg_lock:
            skill_name = self._namespace.get(name_or_mcp)
            entry = self._skills.get(skill_name) if skill_name is not None else None
        if entry is None or skill_name is None:
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "UNKNOWN_SKILL",
                    "detail": f"unknown skill {name_or_mcp!r}",
                },
                status_code=404,
            )

        raw_args = {} if arguments is None else arguments
        if not isinstance(raw_args, dict):
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "INVALID_ARGUMENTS",
                    "detail": "arguments must be a JSON object",
                },
                status_code=400,
            )

        try:
            validate_finite_json(raw_args, f"skill:{skill_name}")
        except (ValueError, TypeError) as exc:
            return SkillResult(
                ok=False,
                payload={"ok": False, "reason": "INVALID_ARGUMENTS", "detail": str(exc)},
                status_code=400,
            )

        if entry.spec.access == "mutate":
            try:
                lease = self.gate.admit(
                    skill_name, expected_stop_generation=expected_stop_generation
                )
            except SkillCancelledError as exc:
                return SkillResult(
                    ok=False,
                    payload={"ok": False, "reason": "CANCELLED", "detail": str(exc)},
                    status_code=409,
                )
            except SkillBusyError as exc:
                return SkillResult(
                    ok=False,
                    payload={"ok": False, "reason": "BUSY", "detail": str(exc)},
                    status_code=409,
                )
            except SkillClosedError as exc:
                return SkillResult(
                    ok=False,
                    payload={"ok": False, "reason": "CLOSED", "detail": str(exc)},
                    status_code=503,
                )
            with lease:
                ctx = SkillContext(
                    invocation_id=lease.invocation_id,
                    skill_name=skill_name,
                    token=lease.token,
                    caller=caller,
                )
                return self._parse_and_run(entry, raw_args, ctx)

        invocation_id = uuid.uuid4().hex
        ctx = SkillContext(
            invocation_id=invocation_id,
            skill_name=skill_name,
            token=CancellationToken(invocation_id),
            caller=caller,
        )
        return self._parse_and_run(entry, raw_args, ctx)

    def _parse_and_run(
        self,
        entry: _RegisteredSkill,
        raw_args: dict[str, Any],
        ctx: SkillContext,
    ) -> SkillResult:
        try:
            ctx.token.raise_if_cancelled()
            parsed = entry.parser(raw_args) if entry.parser is not None else dict(raw_args)
            ctx.token.raise_if_cancelled()
            outcome = entry.handler(parsed, ctx)
        except SkillCancelledError as exc:
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "CANCELLED",
                    "invocation_id": ctx.invocation_id,
                    "detail": str(exc),
                },
                status_code=409,
            )
        except (ValueError, TypeError, KeyError) as exc:
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "INVALID_ARGUMENTS",
                    "invocation_id": ctx.invocation_id,
                    "detail": str(exc),
                },
                status_code=400,
            )
        except Exception as exc:  # noqa: BLE001
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "EXEC_ERROR",
                    "invocation_id": ctx.invocation_id,
                    "detail": str(exc),
                },
                status_code=500,
            )

        if isinstance(outcome, SkillResult):
            res = outcome
        elif isinstance(outcome, dict):
            ok = bool(outcome.get("ok", True))
            res = SkillResult(ok=ok, payload=outcome, status_code=200 if ok else 409)
        else:
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "INTERNAL_ERROR",
                    "invocation_id": ctx.invocation_id,
                    "detail": f"skill {entry.spec.name!r} returned non-dict outcome",
                },
                status_code=500,
            )

        # Guarantee every returned payload is strictly JSON-finite before leaving the registry.
        try:
            validate_finite_json(res.payload, f"result:{entry.spec.name}")
        except (ValueError, TypeError) as exc:
            return SkillResult(
                ok=False,
                payload={
                    "ok": False,
                    "reason": "SERIALIZATION_ERROR",
                    "invocation_id": ctx.invocation_id,
                    "detail": str(exc),
                },
                status_code=500,
            )
        return res
