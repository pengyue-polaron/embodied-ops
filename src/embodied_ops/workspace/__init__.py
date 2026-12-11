"""Unified Web Workspace HTTP shell, auth, and reverse proxies (``embodied-ops[web]``)."""

from .contracts import (
    CameraDescriptor,
    CameraReaderStreamAdapter,
    CameraStreamProvider,
    CapabilityUnavailable,
    CatalogTaskLibraryProvider,
    JsonObject,
    LocalWorkflowProvider,
    ServiceUnavailable,
    TaskLibraryProvider,
    TelemetryProvider,
    TwinProvider,
    Viewer3DKind,
    WorkflowProvider,
    WorkspaceCapabilities,
)
from .credentials import (
    AUTH_DIRECTORY,
    INITIAL_PASSWORD_FILE,
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PASSWORD_FILE,
    SECONDARY_PASSWORD_FILE,
    add_secondary_password,
    change_password,
    provision_credentials,
    set_password,
    verify_password,
)
from .helpers import SignalRingBuffer, probe_http_json, probe_skill_server

__all__ = [
    "AUTH_DIRECTORY",
    "CameraDescriptor",
    "CameraReaderStreamAdapter",
    "CameraStreamProvider",
    "CapabilityUnavailable",
    "CatalogTaskLibraryProvider",
    "INITIAL_PASSWORD_FILE",
    "JsonObject",
    "LocalWorkflowProvider",
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "PASSWORD_FILE",
    "SECONDARY_PASSWORD_FILE",
    "ServiceUnavailable",
    "SignalRingBuffer",
    "TaskLibraryProvider",
    "TelemetryProvider",
    "TwinProvider",
    "Viewer3DKind",
    "WorkflowProvider",
    "WorkspaceCapabilities",
    "add_secondary_password",
    "change_password",
    "probe_http_json",
    "probe_skill_server",
    "provision_credentials",
    "set_password",
    "verify_password",
]


def __getattr__(name: str):
    if name in {"AuthPolicy", "NoAuth", "PasswordCookieAuth", "require_same_origin"}:
        from . import auth

        return getattr(auth, name)
    if name in {
        "ensure_http_client",
        "mount_mjpeg_proxy",
        "mount_skill_proxy",
    }:
        from . import proxies

        return getattr(proxies, name)
    if name in {
        "DEFAULT_ASSET_ROOT",
        "DEFAULT_MAX_BODY_BYTES",
        "WorkspaceConfig",
        "create_workspace_app",
        "run_workspace",
    }:
        from . import server

        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
