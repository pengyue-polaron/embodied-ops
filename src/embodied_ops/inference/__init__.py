"""Shared inference endpoint contract, ownership-safe leases, and GraspGen primitives."""

from .contracts import VALID_INFERENCE_PROTOCOLS, InferenceEndpoint
from .graspgen import (
    GraspCandidate,
    Matrix4x4,
    compose_4x4,
    derive_pre_grasp_pose,
    filter_and_rank_grasps,
    matrix_to_pose,
    pose_to_matrix,
    transform_pose_4x4,
)
from .graspgen_http import GraspGenHttpClient, GraspGenHttpError
from .lease import (
    InferenceLeaseError,
    ManagedInferenceLease,
    ManagedResource,
)

__all__ = [
    "VALID_INFERENCE_PROTOCOLS",
    "GraspCandidate",
    "GraspGenHttpClient",
    "GraspGenHttpError",
    "InferenceEndpoint",
    "InferenceLeaseError",
    "ManagedInferenceLease",
    "ManagedResource",
    "Matrix4x4",
    "compose_4x4",
    "derive_pre_grasp_pose",
    "filter_and_rank_grasps",
    "matrix_to_pose",
    "pose_to_matrix",
    "transform_pose_4x4",
]
