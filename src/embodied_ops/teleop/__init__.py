"""Hardware-independent teleoperation contracts.

The core contracts and geometry helpers remain dependency-free. Import the
optional :mod:`embodied_ops.teleop.zmq_transport` module only in processes that
install the ``teleop-zmq`` extra.
"""

from .contracts import (
    COMMAND_RESULT_SCHEMA,
    COMMAND_SCHEMA,
    FEEDBACK_SCHEMA,
    SOURCE_STATUS_SCHEMA,
    TARGET_SCHEMA,
    TELEOP_COMMAND_NAMES,
    TeleopCommand,
    TeleopCommandName,
    TeleopCommandResult,
    TeleopFeedback,
    TeleopSourceStatus,
    TeleopTarget,
)
from .geometry import AXIS_NAMES, build_axis_map, matrix_to_quat_xyzw
from .mapping import CartesianClutchMapper, CartesianMappingResult
from .safety import CartesianTargetGuard, TargetGuardResult

__all__ = [
    "AXIS_NAMES",
    "COMMAND_RESULT_SCHEMA",
    "COMMAND_SCHEMA",
    "CartesianClutchMapper",
    "CartesianMappingResult",
    "CartesianTargetGuard",
    "FEEDBACK_SCHEMA",
    "SOURCE_STATUS_SCHEMA",
    "TARGET_SCHEMA",
    "TELEOP_COMMAND_NAMES",
    "TargetGuardResult",
    "TeleopCommand",
    "TeleopCommandName",
    "TeleopCommandResult",
    "TeleopFeedback",
    "TeleopSourceStatus",
    "TeleopTarget",
    "build_axis_map",
    "matrix_to_quat_xyzw",
]
