"""Shared runtime state, camera, and fail-closed session lease contracts."""

from .camera import CameraFrame, CameraReader, FreshCameraReader
from .camera_http import CameraPreviewHttpServer, HttpCameraReader
from .contracts import (
    RUNTIME_SNAPSHOT_SCHEMA,
    ArmSample,
    ArmSpec,
    RobotSnapshot,
    StateReader,
    validate_finite_vector,
)
from .lease import (
    CommandLeaseUnavailableError,
    CommandSequenceError,
    FailClosedLeaseError,
    LeaseError,
    LeaseGrant,
    SessionExpiredError,
    SessionLeaseManager,
    SessionMode,
    UncertainLeaseStateError,
)

__all__ = [
    "RUNTIME_SNAPSHOT_SCHEMA",
    "ArmSample",
    "ArmSpec",
    "CameraFrame",
    "CameraPreviewHttpServer",
    "CameraReader",
    "FreshCameraReader",
    "HttpCameraReader",
    "CommandLeaseUnavailableError",
    "CommandSequenceError",
    "FailClosedLeaseError",
    "LeaseError",
    "LeaseGrant",
    "RobotSnapshot",
    "SessionExpiredError",
    "SessionLeaseManager",
    "SessionMode",
    "StateReader",
    "UncertainLeaseStateError",
    "validate_finite_vector",
]
