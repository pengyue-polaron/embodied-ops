"""Pure-stdlib workspace capability contracts and provider adapters."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from embodied_ops.operator_panel.application import (
    CapabilityUnavailable,
    OperatorPanelApplication,
)
from embodied_ops.runtime.camera import CameraFrame, CameraReader
from embodied_ops.task_registry import CollectionTaskLibrary

JsonObject = dict[str, Any]
Viewer3DKind = Literal["none", "three_glb"]


class ServiceUnavailable(RuntimeError):
    """Raised when an upstream daemon (e.g. Operator Session or Skill Server) is unreachable."""


@dataclass(frozen=True)
class CameraDescriptor:
    """Metadata describing one workspace camera role."""

    id: str
    label: str

    def to_dict(self) -> JsonObject:
        return {"id": self.id, "label": self.label}


@dataclass(frozen=True)
class WorkspaceCapabilities:
    """Declarative capability manifest served at ``GET /api/capabilities``."""

    robot_id: str
    title: str
    subtitle: str = ""
    auth_enabled: bool = False
    control_enabled: bool = True
    features: tuple[str, ...] = ("operations", "signals")
    cameras: tuple[CameraDescriptor, ...] = ()
    viewer_3d: Viewer3DKind = "none"
    model_asset_url: str | None = None
    default_tab: str = "collection"

    def to_dict(self) -> JsonObject:
        return {
            "robot_id": self.robot_id,
            "title": self.title,
            "subtitle": self.subtitle,
            "auth_enabled": bool(self.auth_enabled),
            "control_enabled": bool(self.control_enabled),
            "features": list(self.features),
            "cameras": [cam.to_dict() for cam in self.cameras],
            "viewer_3d": self.viewer_3d,
            "model_asset_url": self.model_asset_url,
            "default_tab": self.default_tab,
        }


@runtime_checkable
class WorkflowProvider(Protocol):
    """Supervised workflow backend (local OperatorPanelApplication or remote UDS proxy)."""

    def catalog(self) -> JsonObject: ...
    def status(self) -> JsonObject: ...
    def start(self, payload: JsonObject) -> JsonObject: ...
    def send_input(self, payload: JsonObject) -> JsonObject: ...
    def stop(self, payload: JsonObject) -> JsonObject: ...


@runtime_checkable
class TelemetryProvider(Protocol):
    """Read-only robot state and incremental signal window provider."""

    def state(self) -> JsonObject: ...


@runtime_checkable
class CameraStreamProvider(Protocol):
    """Provides latest JPEG frames for workspace MJPEG and snapshot routes."""

    def roles(self) -> tuple[str, ...]: ...
    def latest_frame(self, role: str, now_s: float) -> CameraFrame | None: ...


@runtime_checkable
class TaskLibraryProvider(Protocol):
    """Provides ``GET/POST /api/collection/tasks`` for the unified Task Picker."""

    def list_tasks(self) -> JsonObject: ...
    def register_task(self, payload: JsonObject) -> JsonObject: ...


@runtime_checkable
class TwinProvider(Protocol):
    """Provides ``POST /api/ik/solve`` and ``POST /api/fk/check`` for the unified 3D View."""

    def solve_ik(self, payload: JsonObject) -> JsonObject: ...
    def check_fk(self, payload: JsonObject) -> JsonObject: ...


class CatalogTaskLibraryProvider:
    """Adapter exposing ``CollectionTaskLibrary`` on ``/api/collection/tasks``."""

    def __init__(self, library: CollectionTaskLibrary, *, control_enabled: bool = True) -> None:
        self.library = library
        self.control_enabled = bool(control_enabled)

    def list_tasks(self) -> JsonObject:
        return {"tasks": self.library.list_tasks()}

    def register_task(self, payload: JsonObject) -> JsonObject:
        if not self.control_enabled:
            raise PermissionError("Workflow controls are disabled")
        if set(payload) != {"task_name"}:
            raise ValueError("Enter a task name.")
        return self.library.register_task(payload["task_name"])


class LocalWorkflowProvider:
    """Adapter exposing an in-process ``OperatorPanelApplication`` as ``WorkflowProvider``."""

    def __init__(
        self,
        app: OperatorPanelApplication,
        *,
        control_enabled: bool = True,
        task_library: CollectionTaskLibrary | None = None,
        on_before_stop: Callable[[JsonObject], None] | None = None,
    ) -> None:
        self.app = app
        self.control_enabled = bool(control_enabled)
        self._task_library = task_library
        self._on_before_stop = on_before_stop

    def catalog(self) -> JsonObject:
        return self.app.catalog()

    def status(self) -> JsonObject:
        snap = dict(self.app.workflow.snapshot())
        snap.setdefault("control_enabled", self.control_enabled)
        return snap

    def camera_health(self) -> JsonObject:
        return self.app.camera_health()

    def start(self, payload: JsonObject) -> JsonObject:
        if not self.control_enabled:
            raise PermissionError("Workflow controls are disabled")
        if (
            self._task_library is not None
            and payload.get("workflow") == "collect"
            and isinstance(payload.get("values"), dict)
            and "task_id" in payload["values"]
        ):
            raw_values = dict(payload["values"])
            task_id = raw_values.pop("task_id")
            if not isinstance(task_id, str) or not task_id.strip():
                raise ValueError("Select a registered task.")
            resolved = self._task_library.resolve_task(task_id.strip())
            raw_values["experiment"] = resolved["collection"]
            raw_values["task"] = resolved["prompt"]
            payload = {**payload, "values": raw_values}
        return self.app.start(payload)

    def send_input(self, payload: JsonObject) -> JsonObject:
        if not self.control_enabled:
            raise PermissionError("Workflow controls are disabled")
        if "run_id" not in payload or "input_revision" not in payload:
            snap = self.app.workflow.snapshot()
            payload = {
                "action": str(payload.get("action", "")),
                "run_id": str(payload.get("run_id") or snap.get("run_id", "")),
                "input_revision": int(payload.get("input_revision", snap.get("input_revision", 0))),
            }
        return self.app.input(payload)

    def stop(self, payload: JsonObject) -> JsonObject:
        if not self.control_enabled:
            raise PermissionError("Workflow controls are disabled")
        snap = self.app.workflow.snapshot()
        run_id = payload.get("run_id")
        if run_id is not None and not isinstance(run_id, str):
            raise ValueError("workflow stop requires a string run_id")
        if isinstance(run_id, str) and run_id:
            if not snap.get("active") or snap.get("run_id") != run_id:
                return self.app.stop({"run_id": run_id})
        if self._on_before_stop is not None and snap.get("active"):
            self._on_before_stop(snap)
        try:
            if isinstance(run_id, str) and run_id:
                return self.app.stop({"run_id": run_id})
            return self.app.workflow.stop()
        except PermissionError:
            return self.app.workflow.snapshot()

    def register(self, payload: JsonObject) -> JsonObject:
        if not self.control_enabled:
            raise PermissionError("Workflow controls are disabled")
        return self.app.register(payload)

    def config_template(self, payload: JsonObject) -> JsonObject:
        return self.app.config_template(payload)

    def validate_config(self, payload: JsonObject) -> JsonObject:
        return self.app.validate_config(payload)

    def create_config(self, payload: JsonObject) -> JsonObject:
        if not self.control_enabled:
            raise PermissionError("Workflow controls are disabled")
        return self.app.create_config(payload)


class CameraReaderStreamAdapter:
    """Wrap any ``embodied_ops.runtime.CameraReader`` for ``WorkspaceServer``."""

    def __init__(self, reader: CameraReader, *, max_age_s: float | None = None) -> None:
        self._reader = reader
        self._max_age_s = max_age_s

    def roles(self) -> tuple[str, ...]:
        return tuple(self._reader.camera_roles())

    def latest_frame(self, role: str, now_s: float | None = None) -> CameraFrame | None:
        _ = now_s
        frame = self._reader.latest_jpeg(role)
        if frame is None:
            return None
        if self._max_age_s is not None:
            age = time.monotonic() - float(frame.monotonic_s)
            if age < -0.05 or age > self._max_age_s:
                return None
        return frame


__all__ = [
    "CameraDescriptor",
    "CameraReaderStreamAdapter",
    "CameraStreamProvider",
    "CapabilityUnavailable",
    "CatalogTaskLibraryProvider",
    "JsonObject",
    "LocalWorkflowProvider",
    "ServiceUnavailable",
    "TaskLibraryProvider",
    "TelemetryProvider",
    "TwinProvider",
    "Viewer3DKind",
    "WorkflowProvider",
    "WorkspaceCapabilities",
]
