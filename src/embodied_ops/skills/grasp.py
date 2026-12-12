"""Shared GraspGen-X catalog entries and SkillRegistry argument parsers."""

from __future__ import annotations

from typing import Any

from .registry import SkillSpec

_TARGET = {
    "frame_id": {"type": "string", "minLength": 1},
    "bbox_xyxy": {
        "type": "array",
        "items": {"type": "integer"},
        "minItems": 4,
        "maxItems": 4,
        "description": "Pixel edges [x0, y0, x1, y1] in the original JPEG, upper bounds exclusive.",
    },
}
_DEFAULT_TOPK = 24


def _schema(properties: dict[str, Any], *required: str) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def grasp_health_spec() -> SkillSpec:
    return SkillSpec(
        name="grasp_health",
        access="read",
        description="Check GraspGen-X status. Returns ok, ready, model, gripper and backend.",
        input_schema=_schema({}),
    )


def grasp_infer_spec() -> SkillSpec:
    topk = {"type": "integer", "minimum": 1, "default": _DEFAULT_TOPK}
    return SkillSpec(
        name="grasp_infer",
        access="read",
        description="Rank grasp candidates for a region of an observed frame without moving.",
        input_schema=_schema({**_TARGET, "topk": topk}, *_TARGET),
    )


def plan_grasp_spec(
    sides: tuple[str, ...] | None = None, default_side: str | None = None
) -> SkillSpec:
    properties = dict(_TARGET)
    if sides is not None:
        side: dict[str, Any] = {"type": "string", "enum": list(sides)}
        if default_side is not None:
            side["default"] = default_side
        properties["side"] = side
    return SkillSpec(
        name="plan_grasp",
        access="read",
        description="Plan a grasp from observe_scene(for_grasp=true) and return a plan_id.",
        input_schema=_schema(properties, *_TARGET),
    )


def execute_grasp_spec() -> SkillSpec:
    return SkillSpec(
        name="execute_grasp",
        access="mutate",
        description="Execute a robot-owned grasp plan and report grasp_held.",
        input_schema=_schema({"plan_id": {"type": "string", "minLength": 1}}, "plan_id"),
    )


def parse_bbox_xyxy(value: object) -> tuple[int, int, int, int]:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 4
        or any(type(v) is not int for v in value)
    ):
        raise ValueError("bbox_xyxy must contain four integers")
    x0, y0, x1, y1 = value
    if x1 <= x0 or y1 <= y0:
        raise ValueError("bbox_xyxy requires x1 > x0 and y1 > y0")
    return x0, y0, x1, y1


def _check_keys(args: dict[str, Any], *allowed: str) -> None:
    extra = args.keys() - set(allowed)
    if extra:
        raise ValueError(f"Unexpected arguments: {', '.join(sorted(extra))}")


def _parse_id(value: object, key: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value


def _target(args: dict[str, Any]) -> dict[str, Any]:
    return {
        "frame_id": _parse_id(args.get("frame_id"), "frame_id"),
        "bbox_xyxy": parse_bbox_xyxy(args.get("bbox_xyxy")),
    }


def parse_grasp_health(args: dict[str, Any]) -> dict[str, Any]:
    _check_keys(args)
    return {}


def parse_grasp_infer(args: dict[str, Any]) -> dict[str, Any]:
    _check_keys(args, *_TARGET, "topk")
    topk = args.get("topk", _DEFAULT_TOPK)
    if type(topk) is not int or topk < 1:
        raise ValueError("topk must be a positive integer")
    return {**_target(args), "topk": topk}


def parse_plan_grasp(
    args: dict[str, Any],
    *,
    sides: tuple[str, ...] | None = None,
    default_side: str | None = None,
) -> dict[str, Any]:
    if sides is None:
        _check_keys(args, *_TARGET)
        return _target(args)
    _check_keys(args, *_TARGET, "side")
    target = _target(args)
    if "side" in args or default_side is not None:
        side = args.get("side", default_side)
        if side not in sides:
            raise ValueError(f"side must be one of {sides}")
        target["side"] = side
    return target


def parse_execute_grasp(args: dict[str, Any]) -> dict[str, Any]:
    _check_keys(args, "plan_id")
    return {"plan_id": _parse_id(args.get("plan_id"), "plan_id")}
