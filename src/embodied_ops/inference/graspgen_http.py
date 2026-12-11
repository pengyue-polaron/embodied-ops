"""Zero-dependency HTTP JSON client for GraspGen-X inference servers."""

from __future__ import annotations

import http.client
import json
import math
import numbers
from collections.abc import Sequence
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..skills.registry import validate_finite_json


class GraspGenHttpError(RuntimeError):
    """Structured error raised on GraspGen HTTP or protocol failures."""

    def __init__(self, message: str, *, status_code: int | None = None, detail: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


def _require_finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{label} must be finite")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{label} must be finite")
    return out


def _normalize_points(points: Sequence[Sequence[Any]], label: str) -> list[list[float]]:
    normalized: list[list[float]] = []
    for idx, pt in enumerate(points):
        if len(pt) != 3:
            raise ValueError(f"{label}[{idx}] must have 3 coordinates")
        normalized.append(
            [
                _require_finite(pt[0], f"{label}[{idx}][0]"),
                _require_finite(pt[1], f"{label}[{idx}][1]"),
                _require_finite(pt[2], f"{label}[{idx}][2]"),
            ]
        )
    return normalized


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key {key!r}")
        out[key] = val
    return out


def _reject_nonfinite_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant {token!r}")


def _decode_json_object(raw: bytes, *, label: str) -> dict[str, Any]:
    if not raw:
        raise GraspGenHttpError(f"{label} returned an empty response body")
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonfinite_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise GraspGenHttpError(f"{label} returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise GraspGenHttpError(f"{label} returned non-object JSON ({type(parsed).__name__})")
    try:
        validate_finite_json(parsed, label)
    except (ValueError, TypeError) as exc:
        raise GraspGenHttpError(f"{label} returned non-finite JSON: {exc}") from exc
    return parsed


class GraspGenHttpClient:
    """Pure-stdlib client for ``/health`` and ``/infer`` on a GraspGen-X HTTP service."""

    def __init__(self, base_url: str = "http://127.0.0.1:8816", timeout_s: float = 30.0) -> None:
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url must be non-empty text")
        self.base_url = base_url.rstrip("/")
        self.timeout_s = _require_finite(timeout_s, "timeout_s")
        if self.timeout_s <= 0:
            raise ValueError("timeout_s must be positive")

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        data = None if payload is None else json.dumps(payload, allow_nan=False).encode("utf-8")
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        label = f"GraspGen {method} {path}"
        try:
            with urlopen(req, timeout=self.timeout_s if timeout_s is None else timeout_s) as resp:
                return _decode_json_object(resp.read(), label=label)
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            detail = body
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict) and "detail" in parsed:
                    detail = str(parsed["detail"])[:500]
            except json.JSONDecodeError:
                pass
            raise GraspGenHttpError(
                f"{label} failed with HTTP {exc.code}: {detail}",
                status_code=exc.code,
                detail=detail,
            ) from exc
        except URLError as exc:
            raise GraspGenHttpError(f"{label} transport failed: {exc.reason}") from exc
        except http.client.HTTPException as exc:
            raise GraspGenHttpError(f"{label} incomplete HTTP response: {exc}") from exc
        except OSError as exc:
            raise GraspGenHttpError(f"{label} transport failed: {exc}") from exc

    def health(self, *, timeout_s: float = 5.0) -> dict[str, Any]:
        return self._request("GET", "/health", timeout_s=timeout_s)

    def infer_from_depth_b64(
        self,
        *,
        depth_mm_b64: str,
        height: int,
        width: int,
        fx: float,
        fy: float,
        cx: float,
        cy: float,
        bbox_xyxy: Sequence[int] | None = None,
        num_grasps: int = 128,
        topk: int = 24,
        collision_filter: bool = True,
        camera_role: str = "agent",
    ) -> dict[str, Any]:
        if not isinstance(depth_mm_b64, str) or not depth_mm_b64:
            raise ValueError("depth_mm_b64 must be non-empty base64 text")
        if height <= 0 or width <= 0:
            raise ValueError("height and width must be positive integers")
        bbox_list: list[int] | None = None
        if bbox_xyxy is not None:
            if len(bbox_xyxy) != 4:
                raise ValueError("bbox_xyxy must contain 4 integers")
            bbox_list = [int(v) for v in bbox_xyxy]
        return self._request(
            "POST",
            "/infer",
            {
                "depth_mm_b64": depth_mm_b64,
                "height": int(height),
                "width": int(width),
                "fx": _require_finite(fx, "fx"),
                "fy": _require_finite(fy, "fy"),
                "cx": _require_finite(cx, "cx"),
                "cy": _require_finite(cy, "cy"),
                "bbox_xyxy": bbox_list,
                "frame": camera_role,
                "num_grasps": int(num_grasps),
                "topk": int(topk),
                "collision_filter": bool(collision_filter),
            },
        )

    def infer_from_pointcloud(
        self,
        object_pc: Sequence[Sequence[Any]],
        scene_pc: Sequence[Sequence[Any]] | None = None,
        *,
        num_grasps: int = 128,
        topk: int = 24,
        collision_filter: bool = True,
        camera_role: str = "agent",
    ) -> dict[str, Any]:
        obj_pts = _normalize_points(object_pc, "object_pc")
        if not obj_pts:
            raise ValueError("object_pc must contain at least one 3D point")
        payload: dict[str, Any] = {
            "object_pc": obj_pts,
            "frame": camera_role,
            "num_grasps": int(num_grasps),
            "topk": int(topk),
            "collision_filter": bool(collision_filter),
        }
        if scene_pc is not None and len(scene_pc) > 0:
            payload["scene_pc"] = _normalize_points(scene_pc, "scene_pc")
        return self._request("POST", "/infer", payload)
