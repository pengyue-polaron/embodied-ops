"""Offline contract checks for GraspGen-X clients, skills and MCP content."""

import json
from io import BytesIO

import pytest

from embodied_ops.inference import GraspCandidate, GraspGenHttpClient, pose_to_matrix
from embodied_ops.skills import (
    SkillMcpBridge,
    SkillRegistry,
    SkillSpec,
    execute_grasp_spec,
    grasp_health_spec,
    grasp_infer_spec,
    parse_bbox_xyxy,
    parse_execute_grasp,
    parse_grasp_health,
    parse_grasp_infer,
    parse_plan_grasp,
    plan_grasp_spec,
)

TARGET = {"frame_id": "rgb-7", "bbox_xyxy": [10, 12, 50, 60]}


def test_candidate_round_trip_and_transform():
    data = {
        "candidate_id": "a",
        "position_m": [1, 2, 3],
        "quat_wxyz": [1, 0, 0, 0],
        "width_m": 0.04,
        "score": 0.8,
        "frame": "wrist",
        "metadata": {"rank": 1},
    }
    candidate = GraspCandidate.from_dict(data, default_id="b")
    assert candidate.to_dict() == data
    moved = candidate.transformed(pose_to_matrix([2, 0, 0], [1, 0, 0, 0]))
    assert moved.to_dict() == {**data, "position_m": [3, 2, 3], "frame": "base"}


def test_candidate_from_inference():
    raw = {"position": [1, 2, 3], "quat_wxyz": [2, 0, 0, 0], "score": 0.9}
    candidate = GraspCandidate.from_dict(raw, default_id="c", default_frame="head")
    assert candidate == GraspCandidate((1, 2, 3), (1, 0, 0, 0), 0.9, frame="head", candidate_id="c")
    assert GraspCandidate.from_dict(raw).to_dict()["candidate_id"] is None
    with pytest.raises(ValueError):
        GraspCandidate.from_dict({**raw, "quat_wxyz": [0, 0, 0, 0]})


def test_shared_infer_endpoint(monkeypatch):
    sent = []

    def post(request, timeout):
        assert request.get_method() == "POST"
        assert request.full_url == "http://test/infer"
        assert timeout == 12
        sent.append(json.loads(request.data))
        return BytesIO(b'{"candidates": []}')

    monkeypatch.setattr("embodied_ops.inference.graspgen_http.urlopen", post)
    client = GraspGenHttpClient("http://test/", timeout_s=12)
    payload = {"frame": "look", "custom": [1, 2]}
    assert client.infer(payload) == {"candidates": []}
    assert sent.pop() == payload
    client.infer_pointclouds([[1, 2, 3]], [[4, 5, 6]])
    assert sent.pop()["scene_pc"] == [[4, 5, 6]]
    client.infer_from_depth_b64(
        depth_mm_b64="aA==",
        height=80,
        width=80,
        fx=1,
        fy=1,
        cx=0,
        cy=0,
        bbox_xyxy=TARGET["bbox_xyxy"],
    )
    assert sent.pop()["bbox_xyxy"] == TARGET["bbox_xyxy"]


def test_grasp_schemas_and_parsers():
    specs = [grasp_health_spec(), grasp_infer_spec(), plan_grasp_spec(), execute_grasp_spec()]
    assert [(spec.name, spec.access) for spec in specs] == [
        ("grasp_health", "read"),
        ("grasp_infer", "read"),
        ("plan_grasp", "read"),
        ("execute_grasp", "mutate"),
    ]
    assert parse_grasp_health({}) == {}
    assert parse_execute_grasp({"plan_id": "p1"}) == {"plan_id": "p1"}
    assert execute_grasp_spec().input_schema["required"] == ["plan_id"]
    infer = grasp_infer_spec().input_schema
    assert infer["required"] == ["frame_id", "bbox_xyxy"]
    assert infer["properties"]["topk"]["default"] == 24
    assert parse_grasp_infer(TARGET) == {**parse_plan_grasp(TARGET), "topk": 24}
    assert parse_grasp_infer({**TARGET, "topk": 3})["topk"] == 3


def test_side_only_available_on_multi_arm_planner():
    assert set(plan_grasp_spec().input_schema["properties"]) == set(TARGET)
    assert parse_plan_grasp(TARGET) == {"frame_id": "rgb-7", "bbox_xyxy": (10, 12, 50, 60)}
    with pytest.raises(ValueError, match="side"):
        parse_plan_grasp({**TARGET, "side": "left"})
    sides = ("left", "right")
    spec = plan_grasp_spec(sides, "right")
    assert spec.input_schema["properties"]["side"] == {
        "type": "string",
        "enum": list(sides),
        "default": "right",
    }
    assert "side" not in spec.input_schema["required"]
    assert parse_plan_grasp(TARGET, sides=sides, default_side="right")["side"] == "right"
    assert parse_plan_grasp({**TARGET, "side": "left"}, sides=sides)["side"] == "left"
    with pytest.raises(ValueError, match="side"):
        parse_plan_grasp({**TARGET, "side": "other"}, sides=sides)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "1234",
        [0, 1, 2],
        [0, 1, 2, 3, 4],
        [0, 1, 0, 3],
        [0, 1, 2, 0],
        [False, 1, 2, 3],
        [0, 1.5, 2, 3],
        [0, 1, float("inf"), 3],
        [0, 1, 2, float("nan")],
    ],
)
def test_invalid_bbox(value):
    with pytest.raises(ValueError, match="bbox_xyxy"):
        parse_bbox_xyxy(value)


@pytest.mark.parametrize(
    ("parser", "args"),
    [
        (parse_grasp_health, {"topk": 1}),
        (parse_grasp_infer, {**TARGET, "topk": True}),
        (parse_grasp_infer, {**TARGET, "topk": 0}),
        (parse_plan_grasp, {**TARGET, "frame_id": 7}),
        (parse_plan_grasp, {"frame_id": "f"}),
        (parse_execute_grasp, {"plan_id": " "}),
    ],
)
def test_invalid_arguments(parser, args):
    with pytest.raises(ValueError):
        parser(args)


@pytest.mark.parametrize("image", ["anBlZw==", "", None])
def test_mcp_jpeg_only_in_image_content(image):
    payload = {"image_jpeg_b64": image, "frame_id": "f"}
    registry = SkillRegistry(robot_id="mock")
    registry.register(SkillSpec("observe_scene", "Observe"), lambda args, ctx: payload)
    response = SkillMcpBridge(registry=registry).handle_request(
        {
            "id": 1,
            "method": "tools/call",
            "params": {"name": "robot_observe_scene"},
        }
    )
    assert response["result"]["isError"] is False
    content = response["result"]["content"]
    images = [part for part in content if part["type"] == "image"]
    assert images == ([{"type": "image", "mimeType": "image/jpeg", "data": image}] if image else [])
    (text,) = [part["text"] for part in content if part["type"] == "text"]
    expected = {"frame_id": "f"} if image else payload
    assert json.loads(text) == {**expected, "ok": True}
