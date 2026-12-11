"""Workflow telemetry status validation shared across operator workspaces."""

from __future__ import annotations

from math import isfinite

from .process import WORKFLOW_STATUS_SCHEMA_VERSION

TELEMETRY_WORKFLOW_STATUS_SCHEMA_VERSION = 2


def sanitize_workflow_status(
    snapshot: object | None,
    *,
    error: str = "",
) -> dict[str, object]:
    """Validate and sanitize an Operator Panel snapshot for wider telemetry."""

    if snapshot is None:
        return {
            "schema_version": TELEMETRY_WORKFLOW_STATUS_SCHEMA_VERSION,
            "available": False,
            "error": error or "Operator Panel unavailable",
        }
    if not isinstance(snapshot, dict):
        raise ValueError("Operator Panel status must be a JSON object")
    if snapshot.get("schema_version") != WORKFLOW_STATUS_SCHEMA_VERSION:
        raise ValueError("Operator Panel status schema version mismatch")
    revision = snapshot.get("revision")
    input_revision = snapshot.get("input_revision")
    active = snapshot.get("active")
    exit_code = snapshot.get("exit_code")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValueError("Operator Panel status revision must be non-negative")
    if (
        isinstance(input_revision, bool)
        or not isinstance(input_revision, int)
        or input_revision < 0
    ):
        raise ValueError("Operator Panel input revision must be non-negative")
    if not isinstance(active, bool):
        raise ValueError("Operator Panel status active must be boolean")
    if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
        raise ValueError("Operator Panel status exit_code must be integer or null")
    text_fields = (
        "run_id",
        "state",
        "workflow",
        "name",
        "started_at",
        "finished_at",
        "input_phase",
        "input_detail",
    )
    if any(not isinstance(snapshot.get(field), str) for field in text_fields):
        raise ValueError("Operator Panel status identity fields must be strings")
    state = snapshot["state"]
    if state not in {
        "idle",
        "running",
        "waiting_for_input",
        "stopping",
        "stopped",
        "succeeded",
        "failed",
    }:
        raise ValueError(f"Operator Panel status state is unsupported: {state!r}")
    status_line = snapshot.get("status_line")
    progress = snapshot.get("progress")
    input_actions = snapshot.get("input_actions")
    if not isinstance(status_line, str):
        raise ValueError("Operator Panel status_line must be a string")
    if not isinstance(progress, list) or not all(isinstance(item, dict) for item in progress):
        raise ValueError("Operator Panel progress must be a list of objects")
    progress_ids: list[str] = []
    for item in progress:
        if set(item) != {"id", "label", "current", "total", "phase", "detail"}:
            raise ValueError("Operator Panel progress entry is invalid")
        progress_id = item["id"]
        if (
            not isinstance(progress_id, str)
            or not progress_id
            or any(not isinstance(item[field], str) for field in ("label", "phase", "detail"))
        ):
            raise ValueError("Operator Panel progress identity is invalid")
        current = item["current"]
        total = item["total"]
        if (
            isinstance(current, bool)
            or not isinstance(current, (int, float))
            or not isfinite(current)
            or current < 0
            or total is not None
            and (
                isinstance(total, bool)
                or not isinstance(total, (int, float))
                or not isfinite(total)
                or total <= 0
                or current > total
            )
        ):
            raise ValueError("Operator Panel progress values are invalid")
        progress_ids.append(progress_id)
    if len(set(progress_ids)) != len(progress_ids):
        raise ValueError("Operator Panel progress ids must not contain duplicates")
    if not isinstance(input_actions, list) or not all(
        isinstance(item, dict) for item in input_actions
    ):
        raise ValueError("Operator Panel input_actions must be a list of objects")
    for action in input_actions:
        if set(action) != {"id", "label", "tone"} or not all(
            isinstance(action[key], str) for key in ("id", "label", "tone")
        ):
            raise ValueError("Operator Panel input action is invalid")
        if (
            not action["id"]
            or not action["label"]
            or action["tone"] not in {"default", "primary", "danger", "quiet"}
        ):
            raise ValueError("Operator Panel input action values are invalid")
    action_ids = [action["id"] for action in input_actions]
    if len(set(action_ids)) != len(action_ids):
        raise ValueError("Operator Panel input action ids must not contain duplicates")
    return {
        "schema_version": TELEMETRY_WORKFLOW_STATUS_SCHEMA_VERSION,
        "source_schema_version": WORKFLOW_STATUS_SCHEMA_VERSION,
        "available": True,
        "revision": revision,
        "input_revision": input_revision,
        "input_phase": snapshot["input_phase"],
        "input_detail": snapshot["input_detail"],
        "run_id": snapshot["run_id"],
        "state": state,
        "active": active,
        "workflow": snapshot["workflow"],
        "name": snapshot["name"],
        "started_at": snapshot["started_at"],
        "finished_at": snapshot["finished_at"],
        "exit_code": exit_code,
        "progress": progress,
        "status_line": status_line,
        "input_actions": input_actions,
    }


__all__ = [
    "TELEMETRY_WORKFLOW_STATUS_SCHEMA_VERSION",
    "sanitize_workflow_status",
]
