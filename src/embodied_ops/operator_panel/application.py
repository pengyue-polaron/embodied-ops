"""Pure-stdlib workflow supervision application for embodied-AI operator panels."""

from __future__ import annotations

import secrets
import threading
from pathlib import Path

from .catalog import (
    validate_panel_catalog,
    validate_registration_submission,
    validate_workflow_submission,
)
from .contracts import JsonObject, PanelAdapter
from .process import WorkflowProcess


class CapabilityUnavailable(LookupError):
    """Raised when an adapter does not implement an optional operator capability."""


class OperatorPanelApplication:
    """Single-owner supervised workflow engine decoupled from HTTP transport."""

    def __init__(self, adapter: PanelAdapter) -> None:
        self.adapter = adapter
        validate_panel_catalog(adapter.catalog())
        self.token = secrets.token_urlsafe(32)
        self.workflow = WorkflowProcess(Path(adapter.repo_root))
        self._mutation_lock = threading.RLock()

    def catalog(self) -> JsonObject:
        return validate_panel_catalog(self.adapter.catalog())

    def camera_health(self) -> JsonObject:
        provider = self.adapter.capabilities.camera
        if provider is None:
            raise CapabilityUnavailable("camera")
        return provider.camera_health()

    def start(self, payload: JsonObject) -> JsonObject:
        workflow = payload.get("workflow")
        values = payload.get("values", {})
        values = validate_workflow_submission(self.catalog(), workflow, values)
        with self._mutation_lock:
            return self.workflow.start(self.adapter.build_launch(workflow, values))

    def input(self, payload: JsonObject) -> JsonObject:
        if set(payload) != {"action", "run_id", "input_revision"}:
            raise ValueError("workflow input requires action, run_id, and input_revision")
        action = payload["action"]
        run_id = payload["run_id"]
        input_revision = payload["input_revision"]
        if not isinstance(action, str) or not isinstance(run_id, str):
            raise ValueError("workflow action and run_id must be strings")
        if isinstance(input_revision, bool) or not isinstance(input_revision, int):
            raise ValueError("workflow input_revision must be an integer")
        return self.workflow.send(
            action,
            run_id=run_id,
            input_revision=input_revision,
        )

    def stop(self, payload: JsonObject) -> JsonObject:
        if set(payload) != {"run_id"} or not isinstance(payload["run_id"], str):
            raise ValueError("workflow stop requires a string run_id")
        return self.workflow.stop(run_id=payload["run_id"])

    def create_config(self, payload: JsonObject) -> JsonObject:
        provider = self.adapter.capabilities.configuration
        if provider is None:
            raise CapabilityUnavailable("configuration")
        with self._mutation_lock:
            if self.workflow.snapshot()["active"]:
                raise RuntimeError("cannot create a configuration while a workflow is active")
            result = provider.create_config(payload)
            return {**result, "catalog": self.catalog()}

    def config_template(self, payload: JsonObject) -> JsonObject:
        provider = self.adapter.capabilities.configuration
        if provider is None:
            raise CapabilityUnavailable("configuration")
        return provider.config_template(payload)

    def validate_config(self, payload: JsonObject) -> JsonObject:
        provider = self.adapter.capabilities.configuration
        if provider is None:
            raise CapabilityUnavailable("configuration")
        return provider.validate_config(payload)

    def register(self, payload: JsonObject) -> JsonObject:
        provider = self.adapter.capabilities.registration
        if provider is None:
            raise CapabilityUnavailable("registration")
        with self._mutation_lock:
            if self.workflow.snapshot()["active"]:
                raise RuntimeError("cannot register repository data while a workflow is active")
            registration = payload.get("registration")
            values = payload.get("values", {})
            values = validate_registration_submission(
                self.catalog(),
                registration,
                values,
            )
            result = provider.register(registration, values)
            return {**result, "catalog": self.catalog()}
