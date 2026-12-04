from __future__ import annotations

import asyncio
import ast
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import uuid
import zlib
import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Literal
from urllib.parse import quote, urlparse, urlsplit, urlunsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Header, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictFloat, ValidationError
try:
    from .g1_arm_sdk import (
        ARM_JOINT_NAMES,
        CONTROL_PERIOD_SECONDS,
        DEFAULT_ARM_POSE_RAD,
        DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        G1ArmSdkError,
        MAX_JOINT_SPEED_RAD_PER_SECOND,
        validate_arm_target,
        validate_arm_target_collision_free,
        validate_arm_transition_collision_free,
    )
    from .g1_robot import (
        CommandValidationError,
        clear_robot_stop_request,
        connect_robot,
        execute_robot_program,
        execute_approved_arm_workspace,
        navigation_set_velocity,
        parse_robot_program,
        probe_locomotion_fsm,
        robot_low_state,
        robot_status,
        send_legacy_mode_input,
        stop_low_state_subscriber,
        stop_navigation_velocity,
        stop_robot,
        test_legacy_arm_targets,
    )
    from .duet_robot import (
        DuetControllerError,
        DuetProgramValidationError,
        connect_controller as connect_duet_controller,
        abort_commissioning as abort_duet_commissioning,
        commissioning_evidence as duet_commissioning_evidence,
        commissioning_status as duet_commissioning_status,
        controller_owns_motion as duet_controller_owns_motion,
        controller_status as duet_controller_status,
        disconnect_controller as disconnect_duet_controller,
        execute_program as execute_duet_program,
        navigation_move as duet_navigation_move,
        request_fsm_transition as request_duet_fsm_transition,
        stop_navigation_motion as stop_duet_navigation_motion,
        _require_hardware_acceptance as _require_duet_hardware_acceptance,
        parse_duet_program,
        review_commissioning_step as review_duet_commissioning_step,
        run_commissioning_step as run_duet_commissioning_step,
        start_commissioning as start_duet_commissioning,
        stop_controller as stop_duet_controller,
    )
    from .camera_discovery import discover_camera_sources
    from .lidar_distance import distance_sensor_status
    from .safe_mode import SAFE_MODE_STOP_MARGIN_METERS
    from .ros.g1_joint_state import JOINT_MOTOR_INDICES
    from .ros_lidar_provider import (
        MAX_CAMERA_FRAME_BYTES,
        MAX_CAMERA_HEIGHT,
        MAX_CAMERA_WIDTH,
        parse_camera_source_specs,
    )
    from .sensor_calibration import automatic_calibration_model, calibration_status
    from .sensor_discovery import discover_sensors
    from .navigation_bridge import (
        NavigationBridgeError,
        navigation_bridge_status,
        navigation_cancel_route,
        navigation_cancel_scan,
        navigation_complete_scan,
        navigation_map_snapshot,
        navigation_operation_status,
        navigation_plan_route,
        navigation_scan_pointcloud,
        navigation_scan_map_snapshot,
        navigation_scan_status,
        navigation_start_scan,
        navigation_start_route,
    )
    from .map_alignment import MapAlignmentError, align_occupancy_maps, transform_pose_between_maps
except ImportError:
    from g1_arm_sdk import (
        ARM_JOINT_NAMES,
        CONTROL_PERIOD_SECONDS,
        DEFAULT_ARM_POSE_RAD,
        DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        G1ArmSdkError,
        MAX_JOINT_SPEED_RAD_PER_SECOND,
        validate_arm_target,
        validate_arm_target_collision_free,
        validate_arm_transition_collision_free,
    )
    from g1_robot import (
        CommandValidationError,
        clear_robot_stop_request,
        connect_robot,
        execute_robot_program,
        execute_approved_arm_workspace,
        navigation_set_velocity,
        parse_robot_program,
        probe_locomotion_fsm,
        robot_low_state,
        robot_status,
        send_legacy_mode_input,
        stop_low_state_subscriber,
        stop_navigation_velocity,
        stop_robot,
        test_legacy_arm_targets,
    )
    from duet_robot import (
        DuetControllerError,
        DuetProgramValidationError,
        connect_controller as connect_duet_controller,
        abort_commissioning as abort_duet_commissioning,
        commissioning_evidence as duet_commissioning_evidence,
        commissioning_status as duet_commissioning_status,
        controller_owns_motion as duet_controller_owns_motion,
        controller_status as duet_controller_status,
        disconnect_controller as disconnect_duet_controller,
        execute_program as execute_duet_program,
        navigation_move as duet_navigation_move,
        request_fsm_transition as request_duet_fsm_transition,
        stop_navigation_motion as stop_duet_navigation_motion,
        _require_hardware_acceptance as _require_duet_hardware_acceptance,
        parse_duet_program,
        review_commissioning_step as review_duet_commissioning_step,
        run_commissioning_step as run_duet_commissioning_step,
        start_commissioning as start_duet_commissioning,
        stop_controller as stop_duet_controller,
    )
    from camera_discovery import discover_camera_sources
    from lidar_distance import distance_sensor_status
    from safe_mode import SAFE_MODE_STOP_MARGIN_METERS
    from ros.g1_joint_state import JOINT_MOTOR_INDICES
    from ros_lidar_provider import (
        MAX_CAMERA_FRAME_BYTES,
        MAX_CAMERA_HEIGHT,
        MAX_CAMERA_WIDTH,
        parse_camera_source_specs,
    )
    from sensor_calibration import automatic_calibration_model, calibration_status
    from sensor_discovery import discover_sensors
    from navigation_bridge import (
        NavigationBridgeError,
        navigation_bridge_status,
        navigation_cancel_route,
        navigation_cancel_scan,
        navigation_complete_scan,
        navigation_map_snapshot,
        navigation_operation_status,
        navigation_plan_route,
        navigation_scan_pointcloud,
        navigation_scan_map_snapshot,
        navigation_scan_status,
        navigation_start_scan,
        navigation_start_route,
    )
    from map_alignment import MapAlignmentError, align_occupancy_maps, transform_pose_between_maps

G1_JOINT_NAMES = tuple(name for name, _ in JOINT_MOTOR_INDICES)
DUET_ARM_JOINT_NAMES = tuple(
    name for name in G1_JOINT_NAMES
    if name.startswith(("left_shoulder_", "right_shoulder_"))
    or name.endswith(("_elbow_joint", "_wrist_roll_joint"))
)

# 确保 unitree_sdk2py 在路径中
# 假设 backend 文件夹与 unitree_sdk2py 同级，或者已安装
sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
PROJECT_ROOT = os.path.dirname(BASE_DIR)
G1_URDF_PATH = os.path.join(PROJECT_ROOT, "g1_23dof.urdf.txt")
STARTER_MOTION_LIBRARY_PATH = os.path.join(PROJECT_ROOT, "motion_library", "library.json")
MAX_NAVIGATION_HOME_REFERENCE_CELLS = 65_536
MAX_NAVIGATION_HOME_REFERENCE_JSON_BYTES = 262_144
CAMERA_FRAME_MIN_INTERVAL_SECONDS = 0.25
CAMERA_FRAME_MAX_AGE_MS = 500
CAMERA_FRAME_MAX_FUTURE_MS = 100
_CAMERA_FRAME_REQUEST_LOCK = threading.Lock()
_CAMERA_FRAME_LAST_REQUEST: dict[tuple[str, str], float] = {}

app = FastAPI()
logger = logging.getLogger(__name__)

# 允许跨域（方便开发调试）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)

@app.middleware("http")
async def prevent_stale_frontend_index(request, call_next):
    response = await call_next(request)
    if request.url.path in {"/", "/index.html", "/arm-motion-planner"}:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

class CodeRequest(BaseModel):
    code: str
    prepare_locomotion: bool = False
    include_command_events: bool = False


class LegacyModeTransitionRequest(BaseModel):
    mode: Literal["zero_movement", "damping", "locked_standing", "running"]
    operator_confirmed_stable: Literal[True]


class DuetProgramRequest(BaseModel):
    code: str


class DuetFsmTransitionRequest(BaseModel):
    target: Literal["passive", "fixstand", "velocity"]
    expected_fsm_id: int = Field(ge=1, le=4)
    operator_confirmed_stable: Literal[True]


class DuetMotionSaveRequest(BaseModel):
    name: str
    code: str


class RobotPoseSample(BaseModel):
    frame_id: str = Field(min_length=1, max_length=128)
    base_frame: str = Field(min_length=1, max_length=128)
    x: float
    y: float
    z: float
    yaw_rad: float
    timestamp: datetime
    age_ms: float
    source: Literal["tf2", "odometry"]


class G1LowStateMotorSample(BaseModel):
    index: int = Field(ge=0, le=63)
    q: float
    dq: float
    tau_est: float


class G1LowStateImuSample(BaseModel):
    rpy: List[float] = Field(min_length=3, max_length=3)
    gyroscope: List[float] = Field(min_length=3, max_length=3)
    accelerometer: List[float] = Field(min_length=3, max_length=3)


class G1LowStateSample(BaseModel):
    timestamp: datetime
    age_ms: float = Field(ge=0, le=250)
    motor_count: int = Field(ge=27, le=64)
    motor_state: List[G1LowStateMotorSample] = Field(min_length=27, max_length=64)
    imu_state: G1LowStateImuSample


class G1LowStateJointMapping(BaseModel):
    joint_name: str = Field(min_length=1, max_length=128)
    motor_index: int = Field(ge=0, le=63)


class G1LowStateCaptureMetadata(BaseModel):
    source: Literal["unitree_sdk2py:rt/lowstate", "ros2:/uni_edu/low_state"]
    status: Literal["recorded", "partial", "unavailable"]
    sample_count: int = Field(ge=0, le=54001)
    failed_polls: int = Field(ge=0, le=54001)
    reason: Optional[str] = Field(default=None, max_length=500)
    motor_joint_mapping: List[G1LowStateJointMapping] = Field(max_length=23)


class DuetArmRecordingFrame(BaseModel):
    time: float
    joints: List[float]
    pose: Optional[RobotPoseSample] = None
    low_state: Optional[G1LowStateSample] = None


class DuetArmRecordingSaveRequest(BaseModel):
    name: str
    frames: List[DuetArmRecordingFrame] = Field(min_length=2, max_length=601)


class G1CommandEvent(BaseModel):
    index: int = Field(ge=1, le=400)
    command: Dict[str, object]
    started_at: datetime
    completed_at: datetime


class RobotMotionRecordingSaveRequest(BaseModel):
    name: str
    controller_version: Literal["legacy", "duet"]
    capture_type: Literal["motion", "position_calibration"] = "motion"
    command: str = Field(max_length=20_000)
    joint_names: List[str]
    captured_at: Optional[datetime] = None
    frames: List[DuetArmRecordingFrame] = Field(min_length=2, max_length=54001)
    low_state_metadata: Optional[G1LowStateCaptureMetadata] = None
    command_events: List[G1CommandEvent] = Field(default_factory=list, max_length=400)


class DuetCommissioningReviewRequest(BaseModel):
    step_index: int
    passed: bool
    observed: bool
    observed_result: str
    notes: str = ""


class DuetCommissioningStepRequest(BaseModel):
    step_index: int


class ConnectRobotRequest(BaseModel):
    interface: Optional[str] = None


class CalibrationLoadTestRequest(BaseModel):
    confirm_stationary: bool
    sample_hz: Literal[10, 15, 20, 30] = 10


class LegacyArmTargetTestRequest(BaseModel):
    target_rad: Optional[List[float]] = Field(default=None, min_length=10, max_length=10)
    targets_rad: Optional[List[List[float]]] = Field(default=None, min_length=1, max_length=130)
    candidate_id: Optional[str] = Field(default=None, max_length=128)
    catalog_id: Optional[str] = Field(default=None, max_length=128)
    hold_seconds: float = Field(default=1.5, ge=0, le=3600)
    transition_seconds: Optional[List[float]] = Field(default=None, min_length=1, max_length=130)
    hold_seconds_by_target: Optional[List[float]] = Field(default=None, min_length=1, max_length=130)
    workspace: Optional[dict] = None
    confirm_robot_stationary: bool
    confirm_arm_area_clear: bool


class ArmWorkspaceImportRequest(BaseModel):
    workspaces: List[dict] = Field(min_length=1, max_length=50)
    export_token: Optional[str] = Field(default=None, max_length=128)


class ArmWorkspaceExportRequest(BaseModel):
    workspace_ids: List[str] = Field(min_length=1, max_length=50)


class ArmMotionApprovalRequest(BaseModel):
    teacher_observation_confirmed: bool
    observation_notes: str = Field(default="", max_length=1000)


class DuetLegacyHandoffRequest(BaseModel):
    operator_confirmed_passive: bool


class HFTextMotionRequest(BaseModel):
    prompt: str

class LoginRequest(BaseModel):
    username: str
    password: str
    role: Optional[str] = None

class SaveCodeRequest(BaseModel):
    name: str
    code: str


class QueueSubmissionRequest(SaveCodeRequest):
    controller_version: Literal["legacy", "duet"] = "legacy"
    planner_request: Optional[dict] = None
    project_snapshot: Optional[dict] = None


class QueueRunRequest(BaseModel):
    item_id: str


class ProjectSaveRequest(BaseModel):
    name: str = "default"
    sceneObjects: List[dict] = []
    plannerWaypoints: List[dict] = []
    generatedCode: str = ""
    duetCode: Optional[str] = None
    plannerMode: Optional[str] = None
    plannerLabel: Optional[str] = None
    plannerVariants: Optional[dict] = None
    selectedPlannerVariant: Optional[str] = None


class NamedProjectSaveRequest(ProjectSaveRequest):
    project_id: Optional[int] = None


class ProjectRenameRequest(BaseModel):
    owner: str
    name: str
    new_name: str


class ProjectDeleteRequest(BaseModel):
    owner: str
    name: str


class StarterMotionCreateRequest(BaseModel):
    name: str
    code: str
    controller_version: Literal["legacy", "duet"]


class StarterMotionUpdateRequest(BaseModel):
    name: str
    code: str


class StarterMotionDuplicateRequest(BaseModel):
    name: Optional[str] = None

class NavigationStartRequest(BaseModel):
    map_id: str
    version: str
    frame_id: str
    waypoints: List[dict]
    planner_mode: Literal["static", "live"] = "static"
    queue_item_id: Optional[str] = None
    operation_kind: Optional[Literal["return_home"]] = None


class CheckpointedPlannerRequest(BaseModel):
    waypoints: List[dict]


class PlannerSettingsRequest(BaseModel):
    active_mode: Literal["manual", "sensor_corrected", "autonomous"]


class LidarScanStartRequest(BaseModel):
    confirm_rotation: bool


class NavigationVelocityRequest(BaseModel):
    vx: StrictFloat
    vy: StrictFloat = 0.0
    vyaw: StrictFloat


class NavigationStopRequest(BaseModel):
    terminal: bool = False
    reason: str = "gateway_stop"


class SharedLidarSettingsRequest(BaseModel):
    show_shared_overlay: bool


class SidebarSettingsRequest(BaseModel):
    locked_panels: List[Literal["blocks", "ide", "planner", "prompt", "camera", "robot-controls"]]


class CommandVisibilitySettingsRequest(BaseModel):
    hidden_command_types: List[str] = Field(max_length=1000)


class SafeModeSettingsRequest(BaseModel):
    enabled: bool


class SimulationVisibilitySettingsRequest(BaseModel):
    show_simulation: bool


class SensorServiceRequest(BaseModel):
    sensor_id: Literal["lidar_driver", "lidar_provider"]
    operation: Literal["start", "stop", "restart", "repair"]


class LidarMapPublishRequest(BaseModel):
    job_id: str

class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "student"


class ClassroomGroupRequest(BaseModel):
    size: int = 25
    name: str = ""


class ClassroomGroupRenameRequest(BaseModel):
    name: str


DB_PATH = os.path.join(os.path.dirname(__file__), "classroom.db")
DEFAULT_USERS: Dict[str, Dict[str, str]] = {
    "teacher": {"username": "teacher", "password": "teacher", "role": "teacher"},
    "student1": {"username": "student1", "password": "student1", "role": "student"},
    "student2": {"username": "student2", "password": "student2", "role": "student"},
}
SESSION_TOKENS: Dict[str, str] = {}
_QUEUE_RUN_LOCK = threading.Lock()
_MOTION_START_LOCK = threading.Lock()
_NAVIGATION_MOTION_LOCK = threading.RLock()
_NAVIGATION_COMMAND_LOCK = threading.Lock()
_CALIBRATION_LOAD_TEST_DURATION_SECONDS = 10.0
_CALIBRATION_LOAD_TEST_LOW_STATE_INTERVAL_SECONDS = 0.1
_ARM_TEST_LOW_STATE_WAIT_SECONDS = 1.0
_NAVIGATION_ACTIVE_STATES = ("accepted", "starting", "running", "cancel_requested", "uncertain")
_WEBSOCKET_TICKETS: Dict[str, tuple[str, float]] = {}
_WEBSOCKET_TICKET_LOCK = threading.Lock()


def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def record_navigation_map_version(metadata: dict):
    conn = get_db_connection()
    conn.execute(
        """
        INSERT OR IGNORE INTO navigation_map_versions (map_id, version, metadata)
        VALUES (?, ?, ?)
        """,
        (metadata["map_id"], metadata["version"], json.dumps(metadata, separators=(",", ":"))),
    )
    conn.commit()
    rows = conn.execute(
        """
        SELECT map_id, version, metadata, first_seen_at
        FROM navigation_map_versions
        ORDER BY first_seen_at DESC, map_id ASC, version DESC
        LIMIT 20
        """
    ).fetchall()
    conn.close()
    return [
        {
            "map_id": row["map_id"],
            "version": row["version"],
            "metadata": json.loads(row["metadata"]),
            "first_seen_at": row["first_seen_at"],
        }
        for row in rows
    ]


def list_navigation_map_versions():
    conn = get_db_connection()
    rows = conn.execute(
        """
        SELECT map_id, version, metadata, first_seen_at
        FROM navigation_map_versions
        ORDER BY first_seen_at DESC, map_id ASC, version DESC
        LIMIT 20
        """
    ).fetchall()
    conn.close()
    return [
        {
            "map_id": row["map_id"],
            "version": row["version"],
            "metadata": json.loads(row["metadata"]),
            "first_seen_at": row["first_seen_at"],
        }
        for row in rows
    ]


def save_navigation_operation(operation: dict, username: str, route: dict) -> None:
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO navigation_operations (
            operation_id, status, username, route, updated_at
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(operation_id)
        DO UPDATE SET status = excluded.status, username = excluded.username, route = excluded.route, updated_at = excluded.updated_at
        """,
        (
            operation["operation_id"],
            operation["status"],
            username,
            json.dumps(route, separators=(",", ":")),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def _pack_navigation_home_reference(snapshot: dict) -> dict:
    metadata = snapshot.get("map") if isinstance(snapshot, dict) else None
    data = snapshot.get("data") if isinstance(snapshot, dict) else None
    if not isinstance(metadata, dict) or not isinstance(data, list):
        raise ValueError("A validated map snapshot is required to save an origin reference.")
    width = metadata.get("width")
    height = metadata.get("height")
    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or width < 1
        or isinstance(height, bool)
        or not isinstance(height, int)
        or height < 1
        or width * height != len(data)
    ):
        raise ValueError("Origin reference map dimensions are invalid.")
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value < -1 or value > 100
        for value in data
    ):
        raise ValueError("Origin reference occupancy values are invalid.")
    stride = max(1, math.ceil(max(width, height) / 256))
    reference_width = math.ceil(width / stride)
    reference_height = math.ceil(height / stride)
    if reference_width * reference_height > MAX_NAVIGATION_HOME_REFERENCE_CELLS:
        raise ValueError("Origin reference map exceeds the bounded storage size.")
    compact_values = bytearray()
    for row_start in range(0, height, stride):
        row_end = min(height, row_start + stride)
        for column_start in range(0, width, stride):
            column_end = min(width, column_start + stride)
            known = False
            occupied = False
            for row in range(row_start, row_end):
                cell_start = row * width + column_start
                for value in data[cell_start:cell_start + column_end - column_start]:
                    known = known or value >= 0
                    occupied = occupied or value >= 65
            compact_values.append(101 if occupied else 1 if known else 0)
    reference_metadata = {
        key: metadata[key]
        for key in (
            "map_id",
            "version",
            "frame_id",
            "resolution_m",
            "origin",
            "updated_at",
        )
        if key in metadata
    }
    reference_metadata.update(
        width=reference_width,
        height=reference_height,
        resolution_m=float(metadata["resolution_m"]) * stride,
    )
    reference = {
        "map": reference_metadata,
        "stride": stride,
        "occupancy_zlib_b64": base64.b64encode(zlib.compress(bytes(compact_values), 6)).decode("ascii"),
    }
    if len(json.dumps(reference, separators=(",", ":")).encode("utf-8")) > MAX_NAVIGATION_HOME_REFERENCE_JSON_BYTES:
        raise ValueError("Origin reference map exceeds the bounded storage size.")
    return reference


def _unpack_navigation_home_reference(reference: object) -> dict:
    if not isinstance(reference, dict) or not isinstance(reference.get("map"), dict):
        raise ValueError("The saved origin has no compatible reference map; set the origin again.")
    metadata = reference["map"]
    width = metadata.get("width")
    height = metadata.get("height")
    encoded = reference.get("occupancy_zlib_b64")
    if (
        isinstance(width, bool)
        or not isinstance(width, int)
        or width < 1
        or isinstance(height, bool)
        or not isinstance(height, int)
        or height < 1
        or width * height > MAX_NAVIGATION_HOME_REFERENCE_CELLS
        or not isinstance(encoded, str)
        or len(encoded) > MAX_NAVIGATION_HOME_REFERENCE_JSON_BYTES
    ):
        raise ValueError("The saved origin reference map is invalid or too large.")
    expected_size = width * height
    try:
        compressed = base64.b64decode(encoded, validate=True)
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(compressed, expected_size + 1)
    except (ValueError, zlib.error) as error:
        raise ValueError("The saved origin reference map is corrupt.") from error
    if len(raw) != expected_size or not decompressor.eof or decompressor.unused_data:
        raise ValueError("The saved origin reference map has an invalid compressed size.")
    return {"map": metadata, "data": [value - 1 for value in raw]}


def get_navigation_home(include_reference: bool = False) -> Optional[dict]:
    conn = get_db_connection()
    row = conn.execute(
        "SELECT map_id, map_version, frame_id, x, y, yaw_rad, set_by, updated_at, reference_map FROM navigation_home WHERE id = 1"
    ).fetchone()
    conn.close()
    if not row:
        return None
    home = {
        "map_id": row["map_id"],
        "map_version": row["map_version"],
        "frame_id": row["frame_id"],
        "x": row["x"],
        "y": row["y"],
        "yaw_rad": row["yaw_rad"],
        "set_by": row["set_by"],
        "updated_at": row["updated_at"],
    }
    if include_reference:
        try:
            home["reference_map"] = json.loads(row["reference_map"]) if row["reference_map"] else None
        except (TypeError, json.JSONDecodeError):
            home["reference_map"] = None
    return home


def save_navigation_home(home: dict, username: str) -> dict:
    updated_at = datetime.now(timezone.utc).isoformat()
    reference_map = home.get("reference_map")
    reference_json = (
        json.dumps(reference_map, separators=(",", ":"))
        if isinstance(reference_map, dict)
        else None
    )
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO navigation_home (id, map_id, map_version, frame_id, x, y, yaw_rad, set_by, updated_at, reference_map)
        VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            map_id = excluded.map_id,
            map_version = excluded.map_version,
            frame_id = excluded.frame_id,
            x = excluded.x,
            y = excluded.y,
            yaw_rad = excluded.yaw_rad,
            set_by = excluded.set_by,
            updated_at = excluded.updated_at,
            reference_map = excluded.reference_map
        """,
        (
            home["map_id"], home["map_version"], home["frame_id"],
            home["x"], home["y"], home["yaw_rad"], username, updated_at, reference_json,
        ),
    )
    conn.commit()
    conn.close()
    return {
        **{key: value for key, value in home.items() if key != "reference_map"},
        "set_by": username,
        "updated_at": updated_at,
    }


def update_navigation_operation(operation_id: str, status: str) -> None:
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO navigation_operations (operation_id, status, username, route, updated_at)
        VALUES (?, ?, 'teacher', '{}', ?)
        ON CONFLICT(operation_id)
        DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at
        """,
        (operation_id, status, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()


def save_lidar_scan(
    job_id: str,
    status: str,
    username: str,
    map_snapshot: Optional[dict] = None,
    pointcloud: Optional[dict] = None,
    rotation_status: Optional[str] = None,
    rotation_radians: Optional[float] = None,
    error: Optional[str] = None,
) -> None:
    map_json = json.dumps(map_snapshot, separators=(",", ":")) if map_snapshot else None
    points_blob = (
        zlib.compress(json.dumps(pointcloud, separators=(",", ":")).encode("utf-8"), level=6)
        if pointcloud else None
    )
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO lidar_scans (
            job_id, status, username, map_snapshot, pointcloud,
            rotation_status, rotation_radians, error, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(job_id) DO UPDATE SET
            status = excluded.status,
            map_snapshot = COALESCE(excluded.map_snapshot, lidar_scans.map_snapshot),
            pointcloud = COALESCE(excluded.pointcloud, lidar_scans.pointcloud),
            rotation_status = COALESCE(excluded.rotation_status, lidar_scans.rotation_status),
            rotation_radians = COALESCE(excluded.rotation_radians, lidar_scans.rotation_radians),
            error = COALESCE(excluded.error, lidar_scans.error),
            updated_at = excluded.updated_at
        """,
        (
            job_id, status, username, map_json, points_blob,
            rotation_status, rotation_radians, error,
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    if status in {"completed", "failed", "canceled"}:
        conn.execute(
            """
            DELETE FROM lidar_scans
            WHERE job_id IN (
                SELECT job_id FROM lidar_scans
                WHERE status IN ('completed', 'failed', 'canceled')
                ORDER BY updated_at DESC
                LIMIT -1 OFFSET 20
            )
            """
        )
    conn.commit()
    conn.close()


def get_lidar_scan(job_id: str):
    conn = get_db_connection()
    row = conn.execute(
        "SELECT job_id, status, username, map_snapshot, pointcloud, updated_at, rotation_status, rotation_radians, error "
        "FROM lidar_scans WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    pointcloud = None
    if row["pointcloud"] is not None:
        pointcloud = json.loads(zlib.decompress(row["pointcloud"]).decode("utf-8"))
    return {
        "job_id": row["job_id"],
        "status": row["status"],
        "username": row["username"],
        "map_snapshot": json.loads(row["map_snapshot"]) if row["map_snapshot"] else None,
        "pointcloud": pointcloud,
        "updated_at": row["updated_at"],
        "rotation_status": row["rotation_status"],
        "rotation_radians": row["rotation_radians"] or 0.0,
        "error": row["error"],
    }


def save_shared_lidar_map(map_snapshot: dict, pointcloud: dict, username: str) -> None:
    map_json = json.dumps(map_snapshot, separators=(",", ":"))
    points_blob = zlib.compress(
        json.dumps(pointcloud, separators=(",", ":")).encode("utf-8"), level=6
    )
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO shared_lidar_map (id, map_snapshot, pointcloud, published_by, published_at)
        VALUES (1, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            map_snapshot = excluded.map_snapshot,
            pointcloud = excluded.pointcloud,
            published_by = excluded.published_by,
            published_at = excluded.published_at
        """,
        (map_json, points_blob, username, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()


def get_shared_lidar_map():
    conn = get_db_connection()
    row = conn.execute(
        "SELECT map_snapshot, pointcloud, published_by, published_at FROM shared_lidar_map WHERE id = 1"
    ).fetchone()
    conn.close()
    if not row:
        return None
    return {
        "map": json.loads(row["map_snapshot"]),
        "pointcloud": json.loads(zlib.decompress(row["pointcloud"]).decode("utf-8")),
        "published_by": row["published_by"],
        "published_at": row["published_at"],
    }


def get_shared_lidar_map_version():
    conn = get_db_connection()
    row = conn.execute("SELECT map_snapshot FROM shared_lidar_map WHERE id = 1").fetchone()
    conn.close()
    if not row:
        return None
    return json.loads(row["map_snapshot"])["map"]["version"]


def get_shared_lidar_overlay_enabled() -> bool:
    conn = get_db_connection()
    row = conn.execute(
        "SELECT show_shared_overlay FROM lidar_settings WHERE id = 1"
    ).fetchone()
    conn.close()
    return bool(row["show_shared_overlay"]) if row else False


def active_navigation_operation():
    conn = get_db_connection()
    placeholders = ",".join("?" for _ in _NAVIGATION_ACTIVE_STATES)
    row = conn.execute(
        f"SELECT operation_id, status FROM navigation_operations WHERE status IN ({placeholders}) "
        "ORDER BY updated_at DESC LIMIT 1",
        _NAVIGATION_ACTIVE_STATES,
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def active_lidar_scan():
    conn = get_db_connection()
    row = conn.execute(
        "SELECT job_id, status FROM lidar_scans WHERE status = 'scanning' ORDER BY updated_at DESC LIMIT 1"
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def _navigation_motion_pin() -> dict:
    conn = get_db_connection()
    row = conn.execute(
        "SELECT operation_id, operation_kind, controller_mode, state, error "
        "FROM navigation_motion_pin WHERE id = 1"
    ).fetchone()
    conn.close()
    return dict(row) if row else {
        "operation_id": None, "operation_kind": None, "controller_mode": None,
        "state": "idle", "error": None,
    }


def _navigation_operation_is_terminal(operation_id: str, operation_kind: str) -> bool:
    conn = get_db_connection()
    if operation_kind == "scan":
        row = conn.execute(
            "SELECT status FROM lidar_scans WHERE job_id = ?", (operation_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT status FROM navigation_operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
    conn.close()
    return bool(row and row["status"] in {"completed", "canceled", "failed", "rejected"})


def _reserve_navigation_motion(operation_id: str, operation_kind: str, mode: str) -> None:
    if mode not in {"legacy", "duet"} or operation_kind not in {"route", "scan"}:
        raise HTTPException(status_code=409, detail="Navigation motion reservation is invalid.")
    with _NAVIGATION_MOTION_LOCK:
        pin = _navigation_motion_pin()
        if pin["state"] == "latched":
            raise HTTPException(
                status_code=503,
                detail="Navigation motion is latched after an unconfirmed stop; onsite inspection/reset is required.",
            )
        if pin["state"] == "stopped" and pin["operation_id"] and _navigation_operation_is_terminal(
            pin["operation_id"], pin["operation_kind"]
        ):
            conn = get_db_connection()
            conn.execute(
                "UPDATE navigation_motion_pin SET operation_id=NULL, operation_kind=NULL, "
                "controller_mode=NULL, state='idle', error=NULL, updated_at=? WHERE id=1",
                (datetime.now(timezone.utc).isoformat(),),
            )
            conn.commit()
            conn.close()
            pin = _navigation_motion_pin()
        if pin["state"] != "idle":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Navigation motion is still reserved by operation {pin['operation_id']} "
                    f"(state {pin['state']})."
                ),
            )
        conn = get_db_connection()
        conn.execute(
            "UPDATE navigation_motion_pin SET operation_id=?, operation_kind=?, controller_mode=?, "
            "state='active', error=NULL, updated_at=? WHERE id=1",
            (operation_id, operation_kind, mode, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
        conn.close()


def _set_navigation_motion_state(operation_id: str, state: str, error: str | None = None) -> None:
    if state not in {"active", "stopped", "latched"}:
        raise ValueError("Invalid navigation motion state.")
    conn = get_db_connection()
    conn.execute(
        "UPDATE navigation_motion_pin SET state=?, error=?, updated_at=? "
        "WHERE id=1 AND operation_id=?",
        (state, error, datetime.now(timezone.utc).isoformat(), operation_id),
    )
    changed = conn.execute("SELECT changes()").fetchone()[0]
    conn.commit()
    conn.close()
    if not changed:
        raise HTTPException(status_code=409, detail="Navigation operation does not own the motion reservation.")


DUET_CONTROLLER_UNIT = "duet-g1-controller.service"


def _navigation_motion_gate() -> None:
    if os.getenv("G1_NAV_EXECUTION_ENABLED", "").strip() != "1":
        raise HTTPException(status_code=503, detail="Physical navigation is disabled.")
    if os.getenv("G1_NAV_CMD_VEL_BRIDGE_VERIFIED", "0").strip() != "1":
        raise HTTPException(status_code=503, detail="The Nav2 velocity bridge is not commissioned.")
    if os.getenv("G1_NAV_CONTROLLER_OWNERSHIP_CONFIRMED", "0").strip() != "1":
        raise HTTPException(status_code=503, detail="Navigation controller ownership is not confirmed.")
    if os.getenv("G1_NAV_LOCOMOTION_OWNER", "").strip() != "nav2_via_active_backend_controller":
        raise HTTPException(
            status_code=503,
            detail="Set the commissioned navigation owner to nav2_via_active_backend_controller.",
        )


def _select_navigation_controller_mode() -> str:
    _navigation_motion_gate()
    sdk = robot_status()
    duet = duet_controller_status()
    try:
        service_state = duet_controller_service_state()
    except DuetControllerError as error:
        raise HTTPException(
            status_code=409,
            detail=f"DUET service/ownership cannot be verified; refusing navigation: {error}",
        ) from error
    if sdk.get("running") or duet.get("programActive"):
        raise HTTPException(status_code=409, detail="A robot program already owns locomotion.")
    duet_owns = (
        service_state == "active"
        and duet.get("connected") is True
        and duet.get("ready") is True
        and duet.get("controlLease") is True
        and duet.get("motionOwner") == "duet"
    )
    if duet_owns:
        try:
            _require_duet_hardware_acceptance()
        except DuetControllerError as error:
            raise HTTPException(
                status_code=409,
                detail=f"DUET navigation requires supervised hardware acceptance: {error}",
            ) from error
        return "duet"
    sdk_owns = (
        sdk.get("sdkAvailable") is True
        and service_state in {"inactive", "dead"}
        and duet.get("motionOwner") == "none"
        and duet.get("controlLease") is not True
        and duet.get("motionActive") is not True
    )
    if sdk_owns:
        return "legacy"
    raise HTTPException(
        status_code=409,
        detail="Neither exactly one verified SDK or DUET locomotion mode is ready; navigation was not started.",
    )


def _verify_pinned_navigation_mode(mode: str) -> None:
    sdk = robot_status()
    duet = duet_controller_status()
    try:
        service_state = duet_controller_service_state()
    except DuetControllerError as error:
        raise HTTPException(status_code=409, detail=f"Controller ownership became unverifiable: {error}") from error
    if sdk.get("running") or duet.get("programActive"):
        raise HTTPException(status_code=409, detail="A robot program conflicts with the pinned navigation owner.")
    if mode == "legacy":
        ready = (
            sdk.get("sdkAvailable") is True
            and service_state in {"inactive", "dead"}
            and duet.get("motionOwner") == "none"
            and duet.get("controlLease") is not True
        )
    else:
        ready = (
            service_state == "active"
            and duet.get("connected") is True
            and duet.get("ready") is True
            and duet.get("controlLease") is True
            and duet.get("motionOwner") == "duet"
        )
    if not ready:
        raise HTTPException(
            status_code=409,
            detail=f"The pinned {mode} locomotion owner is no longer uniquely verified.",
        )


def _verify_navigation_stop_owner(mode: str) -> None:
    sdk = robot_status()
    duet = duet_controller_status()
    try:
        service_state = duet_controller_service_state()
    except DuetControllerError as error:
        raise HTTPException(status_code=409, detail=f"Controller ownership became unverifiable: {error}") from error
    if sdk.get("running") or duet.get("programActive"):
        raise HTTPException(status_code=409, detail="A robot program conflicts with navigation stop ownership.")
    if mode == "legacy":
        ready = (
            sdk.get("sdkAvailable") is True
            and service_state in {"inactive", "dead"}
            and duet.get("motionOwner") == "none"
        )
    else:
        ready = service_state == "active" and duet.get("motionOwner") == "duet"
    if not ready:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot verify sole {mode} ownership for the navigation stop request.",
        )


def _stop_navigation_controller(mode: str) -> dict:
    if mode == "legacy":
        return stop_navigation_velocity()
    if mode == "duet":
        return stop_duet_navigation_motion()
    raise HTTPException(status_code=503, detail="Navigation controller mode is unknown; stop is unconfirmed.")


def _stop_navigation_motion(operation_id: str, *, terminal: bool = False, reason: str = "gateway_stop") -> dict:
    del terminal  # A gateway terminal report does not replace backend operation-state confirmation.
    pin = _navigation_motion_pin()
    if pin["operation_id"] != operation_id or pin["state"] == "idle":
        raise HTTPException(status_code=409, detail="No matching navigation motion reservation exists.")
    if pin["state"] == "latched":
        raise HTTPException(status_code=503, detail="Navigation motion is latched after a previous stop failure.")
    try:
        with _NAVIGATION_COMMAND_LOCK:
            _verify_navigation_stop_owner(pin["controller_mode"])
            result = _stop_navigation_controller(pin["controller_mode"])
        _set_navigation_motion_state(operation_id, "stopped")
        return {**result, "operation_id": operation_id, "reason": reason, "confirmed": True}
    except G1ArmSdkError as error:
        try:
            _set_navigation_motion_state(operation_id, "latched", str(error))
        except Exception:
            pass
        raise HTTPException(
            status_code=503,
            detail=f"Navigation stop failed and motion is latched: {error}",
        ) from error


def _validated_duet_controller_unit() -> Path:
    project_dir = Path(__file__).resolve().parents[1]
    controller_dir = project_dir / "vendor" / "DUET" / "deploy" / "robots" / "g1_23dof"
    unit_path = Path.home() / ".config" / "systemd" / "user" / DUET_CONTROLLER_UNIT
    expected_control_dir = os.getenv("DUET_CONTROL_DIR", "").strip()
    if not expected_control_dir:
        expected_control_dir = str(Path.home() / ".cache" / "uni-edu-duet")
    control_dir_path = Path(expected_control_dir).expanduser()
    if not control_dir_path.is_absolute():
        raise DuetControllerError("DUET_CONTROL_DIR must be absolute before starting the DUET controller.")
    try:
        expected_control_dir = str(control_dir_path.resolve(strict=False))
    except OSError as error:
        raise DuetControllerError(f"Could not resolve DUET_CONTROL_DIR: {error}") from error
    if unit_path.is_symlink() or not unit_path.is_file():
        raise DuetControllerError(
            "The manual DUET controller unit is not installed for this user. "
            "Run backend/install_g1_service.sh on the G1 host first."
        )
    try:
        unit = unit_path.read_text(encoding="utf-8")
    except OSError as error:
        raise DuetControllerError(f"Could not inspect the installed DUET controller unit: {error}") from error
    required = (
        f"WorkingDirectory={controller_dir}",
        f"ExecStart={controller_dir}/build/g1_ctrl --network ",
        f"Environment=DUET_CONTROL_DIR={expected_control_dir}",
        "Environment=DUET_GATEWAY_ENABLED=true",
        "Restart=no",
    )
    if any(entry not in unit for entry in required):
        raise DuetControllerError(
            "The installed DUET controller unit does not match this checkout or the backend "
            "DUET_CONTROL_DIR. Review the unit and rerun G1 setup; it will not be started."
        )
    return unit_path


def _duet_systemctl(*arguments: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["systemctl", "--user", *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DuetControllerError(f"Could not query the DUET user service: {error}") from error


def duet_controller_service_state() -> str:
    _validated_duet_controller_unit()
    result = _duet_systemctl("show", DUET_CONTROLLER_UNIT, "--property=ActiveState", "--value")
    if result.returncode != 0:
        reloaded = _duet_systemctl("daemon-reload")
        if reloaded.returncode != 0:
            detail = (reloaded.stderr or reloaded.stdout).strip()
            raise DuetControllerError(f"Could not reload the installed DUET unit: {detail}")
        result = _duet_systemctl("show", DUET_CONTROLLER_UNIT, "--property=ActiveState", "--value")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise DuetControllerError(f"Could not read DUET controller service state: {detail}")
    return result.stdout.strip()


def start_duet_controller_service() -> str:
    state = duet_controller_service_state()
    if state == "active":
        return state
    if state not in {"inactive", "dead"}:
        raise DuetControllerError(
            f"DUET controller service is {state or 'in an unknown state'}; inspect its user journal "
            "instead of retrying startup."
        )
    controller_dir = (
        Path(__file__).resolve().parents[1]
        / "vendor"
        / "DUET"
        / "deploy"
        / "robots"
        / "g1_23dof"
    )
    _validate_duet_handoff_build(controller_dir)
    started = _duet_systemctl("start", DUET_CONTROLLER_UNIT)
    if started.returncode != 0:
        detail = (started.stderr or started.stdout).strip()
        raise DuetControllerError(
            f"Could not start the installed DUET controller service: {detail or 'systemctl failed'}"
        )
    state = duet_controller_service_state()
    if state != "active":
        raise DuetControllerError(
            f"DUET controller service start did not reach active state (state: {state or 'unknown'}). "
            f"Inspect: journalctl --user -u {DUET_CONTROLLER_UNIT}"
        )
    return state


def stop_duet_controller_service() -> dict:
    state = duet_controller_service_state()
    if state == "active":
        stopped = _duet_systemctl("stop", DUET_CONTROLLER_UNIT)
        if stopped.returncode != 0:
            detail = (stopped.stderr or stopped.stdout).strip()
            raise DuetControllerError(
                f"Could not stop the DUET controller service: {detail or 'systemctl failed'}"
            )
    elif state not in {"inactive", "dead"}:
        raise DuetControllerError(
            f"DUET controller service is {state or 'in an unknown state'}; refusing the handoff."
        )

    state = duet_controller_service_state()
    if state not in {"inactive", "dead"}:
        raise DuetControllerError(
            f"DUET controller service did not become inactive (state: {state or 'unknown'})."
        )
    status = duet_controller_status()
    if (
        status.get("motionOwner") != "none"
        or status.get("programActive") is True
        or status.get("motionActive") is not False
    ):
        raise DuetControllerError(
            "The DUET service is inactive, but the backend cannot confirm released DUET ownership. "
            "Do not connect or run legacy motion; have an onsite operator inspect the G1 host."
        )
    return {
        "controllerServiceActive": False,
        "motionOwner": "none",
        "motionActive": False,
    }


def _validate_duet_handoff_build(controller_dir: Path) -> None:
    binary = controller_dir / "build" / "g1_ctrl"
    deploy_include = controller_dir.parents[1] / "include"
    sources = (
        controller_dir / "CMakeLists.txt",
        controller_dir / "main.cpp",
        deploy_include / "FSM" / "State_Handoff.h",
        deploy_include / "FSM" / "State_FixStand.h",
        deploy_include / "FSM" / "State_RLBase.h",
        deploy_include / "FSM" / "FSMState.h",
        deploy_include / "FSM" / "CtrlFSM.h",
        controller_dir / "include" / "Types.h",
        deploy_include / "unitree_joystick_dsl.hpp",
        controller_dir / "include" / "DuetCommandGateway.h",
        deploy_include / "duet_command_gateway.h",
        deploy_include / "isaaclab" / "envs" / "mdp" / "observations" / "observations.h",
        controller_dir / "src" / "State_RLBase.cpp",
        controller_dir / "src" / "DuetCommandGateway.cpp",
    )
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise DuetControllerError(
            "The DUET controller binary is missing or not executable. Run the G1 setup installer to build it."
        )
    try:
        newest_source = max(source.stat().st_mtime_ns for source in sources)
        binary_mtime = binary.stat().st_mtime_ns
    except OSError as error:
        raise DuetControllerError(f"Could not verify the DUET no-command handoff build: {error}") from error
    if binary_mtime < newest_source:
        raise DuetControllerError(
            "The DUET controller binary predates one or more current handoff, "
            "handheld-mapping, or motion-gateway sources. Rebuild it on the G1 host "
            "with `python3 backend/duet_setup.py --prepare`, then retry Connect. "
            "No controller was started."
        )


def ensure_sdk_motion_available() -> None:
    duet_owns_motion, duet_ownership_error = duet_controller_owns_motion()
    if duet_owns_motion:
        detail = duet_ownership_error or "DUET owns the G1 motion controller; disconnect DUET before using SDK or ROS motion."
        raise HTTPException(status_code=409, detail=detail)
    duet_unit_path = Path.home() / ".config" / "systemd" / "user" / DUET_CONTROLLER_UNIT
    if duet_unit_path.exists() or duet_unit_path.is_symlink():
        try:
            duet_service_state = duet_controller_service_state()
        except DuetControllerError as error:
            raise HTTPException(
                status_code=409,
                detail=f"DUET service state cannot be verified; refusing SDK motion: {error}",
            ) from error
        if duet_service_state not in {"inactive", "dead"}:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"DUET controller service is {duet_service_state or 'in an unknown state'}; "
                    "stop and verify DUET ownership before using legacy SDK motion."
                ),
            )
    operation = active_navigation_operation()
    if operation:
        raise HTTPException(
            status_code=409,
            detail=(
                "ROS navigation owns locomotion "
                f"({operation['status']}, operation {operation['operation_id']}); "
                "wait for a terminal navigation status before connecting or running SDK motion."
            ),
        )
    scan = active_lidar_scan()
    if scan:
        raise HTTPException(
            status_code=409,
            detail=f"LiDAR scan {scan['job_id']} is capturing the room; stop the scan before running SDK motion.",
        )


def list_users():
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT username, role FROM users ORDER BY role ASC, username ASC"
    ).fetchall()
    conn.close()
    return [{"username": row["username"], "role": row["role"]} for row in rows]


def validate_account_credentials(username: str, password: str) -> tuple[str, str]:
    normalized_username = username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", normalized_username):
        raise HTTPException(
            status_code=400,
            detail="Username must be 3–32 characters using letters, numbers, _ or -.",
        )
    if len(password) < 8 or len(password) > 128 or not password.strip():
        raise HTTPException(
            status_code=400,
            detail="Password must be 8–128 characters and cannot be only whitespace.",
        )
    return normalized_username, password


def delete_user_account(username: str, active_username: str) -> None:
    if username == active_username:
        raise HTTPException(status_code=409, detail="You cannot delete the account you are currently using.")

    if not _QUEUE_RUN_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Wait for the running classroom queue item to finish before deleting an account.")

    conn = None
    try:
        conn = get_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute(
            "SELECT username, role FROM users WHERE username = ?",
            (username,),
        ).fetchone()
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")

        if account["role"] == "teacher":
            teacher_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'teacher'"
            ).fetchone()[0]
            if teacher_count <= 1:
                raise HTTPException(status_code=409, detail="The last teacher account cannot be deleted.")

        running_queue_item = conn.execute(
            "SELECT 1 FROM queue WHERE student = ? AND status = 'running' LIMIT 1",
            (username,),
        ).fetchone()
        if running_queue_item:
            raise HTTPException(status_code=409, detail="This account has a running queue item; stop or finish it before deletion.")

        active_navigation = conn.execute(
            "SELECT 1 FROM navigation_operations WHERE username = ? AND status IN ("
            + ",".join("?" for _ in _NAVIGATION_ACTIVE_STATES)
            + ") LIMIT 1",
            (username, *_NAVIGATION_ACTIVE_STATES),
        ).fetchone()
        active_scan = conn.execute(
            "SELECT 1 FROM lidar_scans WHERE username = ? AND status = 'scanning' LIMIT 1",
            (username,),
        ).fetchone()
        if active_navigation or active_scan:
            raise HTTPException(status_code=409, detail="This account owns an active robot operation; wait for it to finish before deletion.")

        for table, owner_column in (
            ("programs", "username"),
            ("projects", "username"),
            ("queue", "student"),
            ("navigation_operations", "username"),
            ("lidar_scans", "username"),
        ):
            conn.execute(f"DELETE FROM {table} WHERE {owner_column} = ?", (username,))
        conn.execute(
            "UPDATE shared_lidar_map SET published_by = 'deleted account' WHERE published_by = ?",
            (username,),
        )
        conn.execute(
            "DELETE FROM classroom_group_members WHERE username = ?",
            (username,),
        )
        conn.execute("DELETE FROM users WHERE username = ?", (username,))
        conn.commit()
    except Exception:
        if conn is not None:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()
        _QUEUE_RUN_LOCK.release()

    for token, token_username in list(SESSION_TOKENS.items()):
        if token_username == username:
            SESSION_TOKENS.pop(token, None)


def init_db():
    conn = get_db_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'student'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS navigation_map_versions (
            map_id TEXT NOT NULL,
            version TEXT NOT NULL,
            metadata TEXT NOT NULL,
            first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (map_id, version)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS navigation_operations (
            operation_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            username TEXT NOT NULL,
            route TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS navigation_motion_pin (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            operation_id TEXT,
            operation_kind TEXT,
            controller_mode TEXT,
            state TEXT NOT NULL DEFAULT 'idle',
            error TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO navigation_motion_pin
            (id, operation_id, operation_kind, controller_mode, state, error, updated_at)
        VALUES (1, NULL, NULL, NULL, 'idle', NULL, ?)
        """,
        (datetime.now(timezone.utc).isoformat(),),
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS navigation_home (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            map_id TEXT NOT NULL,
            map_version TEXT NOT NULL,
            frame_id TEXT NOT NULL,
            x REAL NOT NULL,
            y REAL NOT NULL,
            yaw_rad REAL NOT NULL,
            set_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            reference_map TEXT
        )
        """
    )
    navigation_home_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(navigation_home)").fetchall()
    }
    if "reference_map" not in navigation_home_columns:
        conn.execute("ALTER TABLE navigation_home ADD COLUMN reference_map TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lidar_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            show_shared_overlay INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("INSERT OR IGNORE INTO lidar_settings (id, show_shared_overlay) VALUES (1, 0)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS planner_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            active_mode TEXT NOT NULL DEFAULT 'manual'
        )
        """
    )
    conn.execute("INSERT OR IGNORE INTO planner_settings (id, active_mode) VALUES (1, 'manual')")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS simulation_visibility_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            show_simulation INTEGER NOT NULL DEFAULT 1 CHECK (show_simulation IN (0, 1))
        )
        """
    )
    conn.execute(
        "INSERT OR IGNORE INTO simulation_visibility_settings (id, show_simulation) VALUES (1, 1)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS teacher_sidebar_settings (
            username TEXT PRIMARY KEY,
            locked_panels TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_sidebar_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            locked_panels TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO classroom_sidebar_settings (id, locked_panels, updated_at)
        SELECT 1, locked_panels, updated_at
        FROM teacher_sidebar_settings
        ORDER BY updated_at DESC
        LIMIT 1
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_command_visibility_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            hidden_command_types TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO classroom_command_visibility_settings (id, hidden_command_types)
        VALUES (1, '[]')
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS teacher_safe_mode_settings (
            username TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_user_data_versions (
            username TEXT PRIMARY KEY,
            revision INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_groups (
            group_number INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_group_members (
            username TEXT PRIMARY KEY,
            group_number INTEGER NOT NULL,
            account_number INTEGER NOT NULL,
            UNIQUE (group_number, account_number)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_account_passwords (
            account_number INTEGER PRIMARY KEY,
            password TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS classroom_migrations (
            migration_id TEXT PRIMARY KEY,
            completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lidar_scans (
            job_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            username TEXT NOT NULL,
            map_snapshot TEXT,
            pointcloud BLOB,
            rotation_status TEXT,
            rotation_radians REAL,
            error TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    lidar_scan_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(lidar_scans)").fetchall()
    }
    for column, sql_type in (
        ("rotation_status", "TEXT"),
        ("rotation_radians", "REAL"),
        ("error", "TEXT"),
    ):
        if column not in lidar_scan_columns:
            conn.execute(f"ALTER TABLE lidar_scans ADD COLUMN {column} {sql_type}")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shared_lidar_map (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            map_snapshot TEXT NOT NULL,
            pointcloud BLOB NOT NULL,
            published_by TEXT NOT NULL,
            published_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS programs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            code TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(username, name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS queue (
            id TEXT PRIMARY KEY,
            student TEXT NOT NULL,
            name TEXT NOT NULL,
            code TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            controller_version TEXT NOT NULL DEFAULT 'legacy',
            planner_request TEXT,
            project_snapshot TEXT,
            result_project_owner TEXT,
            result_project_name TEXT
        )
        """
    )
    queue_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(queue)").fetchall()
    }
    if "controller_version" not in queue_columns:
        conn.execute(
            "ALTER TABLE queue ADD COLUMN controller_version TEXT NOT NULL DEFAULT 'legacy'"
        )
    if "planner_request" not in queue_columns:
        conn.execute("ALTER TABLE queue ADD COLUMN planner_request TEXT")
    if "project_snapshot" not in queue_columns:
        conn.execute("ALTER TABLE queue ADD COLUMN project_snapshot TEXT")
    if "result_project_owner" not in queue_columns:
        conn.execute("ALTER TABLE queue ADD COLUMN result_project_owner TEXT")
    if "result_project_name" not in queue_columns:
        conn.execute("ALTER TABLE queue ADD COLUMN result_project_name TEXT")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            scene_objects TEXT NOT NULL DEFAULT '[]',
            planner_waypoints TEXT NOT NULL DEFAULT '[]',
            generated_code TEXT NOT NULL DEFAULT '',
            duet_code TEXT,
            status TEXT NOT NULL DEFAULT 'approved',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(username, name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS duet_motions (
            motion_id TEXT NOT NULL,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            code TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, motion_id),
            UNIQUE (username, name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS duet_arm_recordings (
            recording_id TEXT NOT NULL,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            frames TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            captured_at TEXT NOT NULL DEFAULT '',
            low_state_metadata TEXT NOT NULL DEFAULT '{}',
            command_events TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (username, recording_id),
            UNIQUE (username, name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS legacy_arm_workspaces (
            workspace_id TEXT NOT NULL,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            workspace_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, workspace_id),
            UNIQUE (username, name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS legacy_arm_test_evidence (
            evidence_id TEXT PRIMARY KEY,
            workspace_id TEXT NOT NULL,
            username TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS legacy_arm_workspace_exports (
            token_hash TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    recording_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(duet_arm_recordings)").fetchall()
    }
    if "controller_version" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN controller_version TEXT NOT NULL DEFAULT 'duet'"
        )
    if "command" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN command TEXT NOT NULL DEFAULT ''"
        )
    if "joint_names" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN joint_names TEXT NOT NULL DEFAULT '[]'"
        )
    if "capture_type" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN capture_type TEXT NOT NULL DEFAULT 'motion'"
        )
    conn.execute(
        "UPDATE duet_arm_recordings SET joint_names = ? WHERE joint_names = '[]'",
        (json.dumps(DUET_ARM_JOINT_NAMES, separators=(",", ":")),),
    )
    if "captured_at" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN captured_at TEXT NOT NULL DEFAULT ''"
        )
    if "low_state_metadata" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN low_state_metadata TEXT NOT NULL DEFAULT '{}'"
        )
    if "command_events" not in recording_columns:
        conn.execute(
            "ALTER TABLE duet_arm_recordings ADD COLUMN command_events TEXT NOT NULL DEFAULT '[]'"
        )
    conn.execute(
        """
        UPDATE duet_arm_recordings
        SET captured_at = REPLACE(created_at, ' ', 'T') || 'Z'
        WHERE captured_at = ''
        """
    )
    conn.execute(
            """
            CREATE TABLE IF NOT EXISTS starter_motions (
                motion_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                controller_version TEXT NOT NULL CHECK (controller_version IN ('legacy', 'duet')),
                code TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (controller_version, name COLLATE NOCASE)
            )
            """
    )
    project_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()
    }
    if "duet_code" not in project_columns:
        conn.execute("ALTER TABLE projects ADD COLUMN duet_code TEXT")
    if "status" not in project_columns:
        conn.execute(
            "ALTER TABLE projects ADD COLUMN status TEXT NOT NULL DEFAULT 'approved'"
        )
    for user in DEFAULT_USERS.values():
        conn.execute(
            "INSERT OR IGNORE INTO users (username, password, role) VALUES (?, ?, ?)",
            (user["username"], user["password"], user["role"]),
        )
    conn.commit()
    conn.close()


def _classroom_group_password(conn: sqlite3.Connection, account_number: int) -> str:
    row = conn.execute(
        "SELECT password FROM classroom_account_passwords WHERE account_number = ?",
        (account_number,),
    ).fetchone()
    if row:
        return row["password"]
    existing_passwords = {
        row["password"]
        for row in conn.execute(
            "SELECT password FROM classroom_account_passwords"
        ).fetchall()
    }
    password = f"{secrets.randbelow(100_000_000):08d}"
    while existing_passwords and len(existing_passwords) == 1 and password in existing_passwords:
        password = f"{secrets.randbelow(100_000_000):08d}"
    conn.execute(
        "INSERT INTO classroom_account_passwords (account_number, password) VALUES (?, ?)",
        (account_number, password),
    )
    return password


def _classroom_group_credentials(
    conn: sqlite3.Connection,
    group_number: int,
) -> list[dict]:
    rows = conn.execute(
        """
        SELECT member.username, member.account_number, password.password
        FROM classroom_group_members AS member
        JOIN classroom_account_passwords AS password
          ON password.account_number = member.account_number
        JOIN users ON users.username = member.username AND users.role = 'student'
        WHERE member.group_number = ?
        ORDER BY member.account_number
        """,
        (group_number,),
    ).fetchall()
    return [
        {
            "username": row["username"],
            "password": row["password"],
            "account_number": row["account_number"],
        }
        for row in rows
    ]


def _migrate_legacy_guest_group(conn: sqlite3.Connection) -> None:
    migration_id = "legacy-guest-accounts-001-025-to-group-1"
    if conn.execute(
        "SELECT 1 FROM classroom_migrations WHERE migration_id = ?",
        (migration_id,),
    ).fetchone():
        return

    legacy_accounts = conn.execute(
        """
        SELECT username, role FROM users
        WHERE username BETWEEN '001' AND '025'
          AND length(username) = 3
          AND username GLOB '[0-9][0-9][0-9]'
        ORDER BY username
        """
    ).fetchall()
    if not legacy_accounts:
        conn.execute(
            "INSERT INTO classroom_migrations (migration_id) VALUES (?)",
            (migration_id,),
        )
        return

    if any(account["role"] != "student" for account in legacy_accounts):
        raise HTTPException(
            status_code=409,
            detail="Legacy accounts 001–025 include a non-student account and cannot be migrated automatically.",
        )
    legacy_usernames = tuple(account["username"] for account in legacy_accounts)
    placeholders = ",".join("?" for _ in legacy_usernames)
    active_queue = conn.execute(
        f"SELECT 1 FROM queue WHERE student IN ({placeholders}) AND status = 'running' LIMIT 1",
        legacy_usernames,
    ).fetchone()
    active_navigation = conn.execute(
        f"""
        SELECT 1 FROM navigation_operations
        WHERE username IN ({placeholders}) AND status IN (
            {",".join("?" for _ in _NAVIGATION_ACTIVE_STATES)}
        ) LIMIT 1
        """,
        (*legacy_usernames, *_NAVIGATION_ACTIVE_STATES),
    ).fetchone()
    active_scan = conn.execute(
        f"SELECT 1 FROM lidar_scans WHERE username IN ({placeholders}) AND status = 'scanning' LIMIT 1",
        legacy_usernames,
    ).fetchone()
    if active_queue or active_navigation or active_scan:
        raise HTTPException(
            status_code=409,
            detail="Legacy guest accounts have active classroom or robot operations; wait for them to finish before migration.",
        )

    legacy_by_slot = {
        int(account["username"]): account["username"]
        for account in legacy_accounts
    }
    for group_number in (1, 2):
        for account_number in range(1, 26):
            target = f"{group_number}{account_number:02d}"
            if conn.execute("SELECT 1 FROM users WHERE username = ?", (target,)).fetchone():
                source = legacy_by_slot.get(account_number, f"account {account_number:02d}")
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot migrate {source} to {target}: that username already exists.",
                )

    conn.executemany(
        "INSERT INTO classroom_groups (group_number, name) VALUES (?, ?)",
        ((1, "Class 1"), (2, "Class 2")),
    )
    for account_number in range(1, 26):
        old_username = legacy_by_slot.get(account_number)
        first_username = f"1{account_number:02d}"
        password = _classroom_group_password(conn, account_number)
        if old_username:
            conn.execute(
                "UPDATE users SET username = ?, password = ? WHERE username = ?",
                (first_username, password, old_username),
            )
            for table, owner_column in (
                ("programs", "username"),
                ("projects", "username"),
                ("queue", "student"),
                ("navigation_operations", "username"),
                ("lidar_scans", "username"),
                ("duet_motions", "username"),
                ("classroom_user_data_versions", "username"),
            ):
                conn.execute(
                    f"UPDATE {table} SET {owner_column} = ? WHERE {owner_column} = ?",
                    (first_username, old_username),
                )
            conn.execute(
                "UPDATE queue SET result_project_owner = ? WHERE result_project_owner = ?",
                (first_username, old_username),
            )
            conn.execute(
                "UPDATE shared_lidar_map SET published_by = ? WHERE published_by = ?",
                (first_username, old_username),
            )
        else:
            conn.execute(
                "INSERT INTO users (username, password, role) VALUES (?, ?, 'student')",
                (first_username, password),
            )
        conn.execute(
            """
            INSERT INTO classroom_group_members (username, group_number, account_number)
            VALUES (?, 1, ?)
            """,
            (first_username, account_number),
        )

        second_username = f"2{account_number:02d}"
        conn.execute(
            "INSERT INTO users (username, password, role) VALUES (?, ?, 'student')",
            (second_username, password),
        )
        conn.execute(
            """
            INSERT INTO classroom_group_members (username, group_number, account_number)
            VALUES (?, 2, ?)
            """,
            (second_username, account_number),
        )

    conn.execute(
        "INSERT INTO classroom_migrations (migration_id) VALUES (?)",
        (migration_id,),
    )


def get_user_from_db(username: str):
    conn = get_db_connection()
    row = conn.execute(
        "SELECT username, password, role FROM users WHERE username = ?",
        (username,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    return {"username": row["username"], "password": row["password"], "role": row["role"]}


def get_user_from_token(token: Optional[str]):
    if not token:
        return None
    username = SESSION_TOKENS.get(token)
    if not username:
        return None
    return get_user_by_username(username)


def get_user_by_username(username: str):
    user = get_user_from_db(username)
    if user:
        return user
    return None


def get_saved_codes_for_user(username: str):
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT name, code FROM programs WHERE username = ? ORDER BY created_at DESC",
        (username,),
    ).fetchall()
    conn.close()
    return [{"name": row["name"], "code": row["code"]} for row in rows]


def get_starter_motion_codes() -> list[dict]:
    try:
        with open(STARTER_MOTION_LIBRARY_PATH, encoding="utf-8") as library_file:
            entries = json.load(library_file)
    except (OSError, json.JSONDecodeError) as error:
        logger.error("Could not load the built-in starter motion library: %s", error)
        return []
    if not isinstance(entries, list):
        logger.error("Built-in starter motion library must contain a JSON list.")
        return []
    return [
        entry
        for entry in entries
        if isinstance(entry, dict)
        and isinstance(entry.get("name"), str)
        and isinstance(entry.get("code"), str)
        and entry.get("controller_version") in {"legacy", "duet"}
    ]


def list_queue_items():
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT id, student, name, code, status, created_at, controller_version, planner_request, project_snapshot, "
        "result_project_owner, result_project_name "
        "FROM queue ORDER BY created_at ASC"
    ).fetchall()
    conn.close()
    items = []
    for row in rows:
        try:
            planner_request = json.loads(row["planner_request"]) if row["planner_request"] else None
        except (TypeError, json.JSONDecodeError):
            planner_request = None
        try:
            project_snapshot = json.loads(row["project_snapshot"]) if row["project_snapshot"] else None
        except (TypeError, json.JSONDecodeError):
            project_snapshot = None
        result_project = None
        if row["result_project_owner"] and row["result_project_name"]:
            result_project = get_project_for_user(row["result_project_owner"], row["result_project_name"])
            if result_project:
                result_project["username"] = row["result_project_owner"]
        items.append({
            "id": row["id"],
            "student": row["student"],
            "name": row["name"],
            "code": row["code"],
            "status": row["status"],
            "created_at": row["created_at"],
            "controller_version": row["controller_version"],
            "planner_request": planner_request,
            "project_snapshot": project_snapshot,
            "result_project": result_project,
        })
    return [
        item for item in items
    ]


def upsert_program(username: str, name: str, code: str):
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO programs (username, name, code)
        VALUES (?, ?, ?)
        ON CONFLICT(username, name)
        DO UPDATE SET code = excluded.code, created_at = CURRENT_TIMESTAMP
        """,
        (username, name, code),
    )
    conn.commit()
    conn.close()


def insert_queue_item(
    student: str,
    name: str,
    code: str,
    controller_version: Literal["legacy", "duet"] = "legacy",
    planner_request: Optional[dict] = None,
    project_snapshot: Optional[dict] = None,
):
    item_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    planner_request_json = (
        json.dumps(planner_request, separators=(",", ":"), allow_nan=False)
        if planner_request is not None
        else None
    )
    project_snapshot_json = (
        json.dumps(project_snapshot, separators=(",", ":"), allow_nan=False)
        if project_snapshot is not None
        else None
    )
    conn = get_db_connection()
    conn.execute(
        "INSERT INTO queue (id, student, name, code, status, created_at, controller_version, planner_request, project_snapshot) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item_id, student, name, code, "queued", now, controller_version, planner_request_json, project_snapshot_json),
    )
    conn.commit()
    conn.close()
    return {
        "id": item_id,
        "student": student,
        "name": name,
        "code": code,
        "status": "queued",
        "created_at": now,
        "controller_version": controller_version,
        "planner_request": planner_request,
        "project_snapshot": project_snapshot,
        "result_project": None,
    }


def delete_queue_item_by_id(item_id: str):
    conn = get_db_connection()
    result = conn.execute("DELETE FROM queue WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    return result.rowcount > 0


def clear_queue_items():
    conn = get_db_connection()
    result = conn.execute("DELETE FROM queue WHERE status != 'running'")
    conn.commit()
    conn.close()
    return result.rowcount


def list_projects_for_user(username: str):
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT id, username, name, scene_objects, planner_waypoints, generated_code, duet_code, status "
        "FROM projects WHERE username = ? ORDER BY updated_at DESC",
        (username,),
    ).fetchall()
    conn.close()
    return [_serialize_project_row(row) for row in rows]


def list_all_projects(user: Optional[dict] = None):
    conn = get_db_connection()
    if user is None or user["role"] == "teacher":
        if user is None:
            rows = conn.execute(
                "SELECT id, username, name, scene_objects, planner_waypoints, generated_code, duet_code, status "
                "FROM projects ORDER BY updated_at DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, username, name, scene_objects, planner_waypoints, generated_code, duet_code, status "
                "FROM projects WHERE status != 'private' OR username = ? ORDER BY updated_at DESC",
                (user["username"],),
            ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, username, name, scene_objects, planner_waypoints, generated_code, duet_code, status "
            "FROM projects WHERE status = 'approved' OR username = ? ORDER BY updated_at DESC",
            (user["username"],),
        ).fetchall()
    conn.close()
    return [_serialize_project_row(row) for row in rows]


def _serialize_project_row(row: sqlite3.Row) -> dict:
    generated_code = row["generated_code"] or ""
    return {
        "id": row["id"],
        "username": row["username"],
        "name": row["name"],
        "sceneObjects": __safe_json_load(row["scene_objects"]),
        "plannerWaypoints": __safe_json_load(row["planner_waypoints"]),
        "generatedCode": generated_code.split("\n", 1)[1]
        if generated_code.startswith("# __PLANNER_META__") and "\n" in generated_code
        else generated_code,
        "duetCode": row["duet_code"] or "",
        "status": row["status"],
        **_project_planner_metadata(generated_code),
    }


def __safe_json_load(value: Optional[str]):
    if not value:
        return []
    try:
        return json.loads(value)
    except Exception:
        return []


def _planner_project_meta_payload(payload: dict) -> dict:
    meta = {}
    for key in ("plannerMode", "plannerLabel", "plannerVariants", "selectedPlannerVariant"):
        value = payload.get(key)
        if value not in (None, "", [], {}):
            meta[key] = value
    return meta


def _annotate_generated_code(code: str, payload: dict) -> str:
    meta = _planner_project_meta_payload(payload)
    if isinstance(code, str) and code.startswith("# __PLANNER_META__"):
        code = code.split("\n", 1)[1] if "\n" in code else ""
    if not meta:
        return code or ""
    serialized = json.dumps(meta, separators=(",", ":"), ensure_ascii=True)
    return f"# __PLANNER_META__ {serialized}\n{code or ''}".strip() + ("\n" if code else "")


def _project_planner_metadata(code: str) -> dict:
    if not isinstance(code, str) or not code.startswith("# __PLANNER_META__"):
        return {}
    try:
        metadata = json.loads(code.split("\n", 1)[0].split("__PLANNER_META__", 1)[1].strip())
    except (IndexError, json.JSONDecodeError):
        return {}
    return metadata if isinstance(metadata, dict) else {}


def get_project_for_user(username: str, name: str = "default"):
    conn = get_db_connection()
    row = conn.execute(
        "SELECT id, username, name, scene_objects, planner_waypoints, generated_code, duet_code, status "
        "FROM projects WHERE username = ? AND name = ?",
        (username, name),
    ).fetchone()
    conn.close()
    if not row:
        return None
    return _serialize_project_row(row)


def save_project_for_user(username: str, payload: dict, status: str = "approved"):
    name = (payload.get("name") or "default").strip() or "default"
    generated_code = _annotate_generated_code(payload.get("generatedCode", ""), payload)
    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO projects (username, name, scene_objects, planner_waypoints, generated_code, duet_code, status)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(username, name)
        DO UPDATE SET scene_objects = excluded.scene_objects,
                      planner_waypoints = excluded.planner_waypoints,
                      generated_code = excluded.generated_code,
                      duet_code = COALESCE(excluded.duet_code, projects.duet_code),
                      updated_at = CURRENT_TIMESTAMP
        """,
        (
            username,
            name,
            json.dumps(payload.get("sceneObjects", [])),
            json.dumps(payload.get("plannerWaypoints", [])),
            generated_code,
            payload.get("duetCode"),
            status,
        ),
    )
    conn.commit()
    conn.close()
    return get_project_for_user(username, name)


def save_named_project(user: dict, payload: dict, project_id: Optional[int] = None) -> dict:
    name = (payload.get("name") or "").strip()
    if not name or len(name) > 120:
        raise HTTPException(status_code=400, detail="Project name must contain 1 to 120 characters.")
    if user["role"] == "teacher" and project_id is not None:
        conn = get_db_connection()
        existing = conn.execute(
            "SELECT username, name FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if not existing:
            conn.close()
            raise HTTPException(status_code=404, detail="Project not found.")
        generated_code = _annotate_generated_code(payload.get("generatedCode", ""), payload)
        try:
            conn.execute(
                """
                UPDATE projects
                SET name = ?, scene_objects = ?, planner_waypoints = ?, generated_code = ?,
                    duet_code = ?, status = 'approved', updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    name,
                    json.dumps(payload.get("sceneObjects", [])),
                    json.dumps(payload.get("plannerWaypoints", [])),
                    generated_code,
                    payload.get("duetCode"),
                    project_id,
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError as error:
            conn.rollback()
            raise HTTPException(
                status_code=409,
                detail="A project with that name already exists for its owner.",
            ) from error
        finally:
            conn.close()
        saved = get_project_for_user(existing["username"], name)
        return {**saved, "username": existing["username"]}

    owner = user["username"]
    status = "pending" if user["role"] == "student" else "approved"
    conn = get_db_connection()
    try:
        if user["role"] == "student":
            private_copy = conn.execute(
                "SELECT id FROM projects WHERE username = ? AND name = ? AND status = 'private'",
                (owner, name),
            ).fetchone()
            if private_copy:
                conn.execute(
                    """
                    UPDATE projects
                    SET scene_objects = ?, planner_waypoints = ?, generated_code = ?, duet_code = ?,
                        status = 'pending', updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        json.dumps(payload.get("sceneObjects", [])),
                        json.dumps(payload.get("plannerWaypoints", [])),
                        _annotate_generated_code(payload.get("generatedCode", ""), payload),
                        payload.get("duetCode"),
                        private_copy["id"],
                    ),
                )
                conn.commit()
                saved = get_project_for_user(owner, name)
                return {**saved, "username": owner}
        for suffix in range(1, 1000):
            suffix_text = f" ({suffix})"
            candidate = name if suffix == 1 else f"{name[: 120 - len(suffix_text)]}{suffix_text}"
            generated_code = _annotate_generated_code(payload.get("generatedCode", ""), payload)
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO projects
                        (username, name, scene_objects, planner_waypoints, generated_code, duet_code, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        owner,
                        candidate,
                        json.dumps(payload.get("sceneObjects", [])),
                        json.dumps(payload.get("plannerWaypoints", [])),
                        generated_code,
                        payload.get("duetCode"),
                        status,
                    ),
                )
                conn.commit()
                saved = get_project_for_user(owner, candidate)
                return {**saved, "id": cursor.lastrowid, "username": owner}
            except sqlite3.IntegrityError:
                conn.rollback()
    finally:
        conn.close()
    raise HTTPException(status_code=409, detail="Could not generate a unique project name.")


def _validate_duet_motion_name(name: str) -> str:
    if not isinstance(name, str):
        raise HTTPException(status_code=400, detail="Motion name must be text.")
    normalized = name.strip()
    if (
        not normalized
        or len(normalized) > 40
        or any(ord(character) < 32 or ord(character) == 127 for character in normalized)
    ):
        raise HTTPException(
            status_code=400,
            detail="Motion names must contain 1 to 40 printable characters.",
        )
    return normalized


def list_duet_motions_for_user(username: str) -> list[dict]:
    conn = get_db_connection()
    rows = conn.execute(
        """
        SELECT motion_id, name, code, created_at
        FROM duet_motions
        WHERE username = ?
        ORDER BY name COLLATE NOCASE, motion_id
        """,
        (username,),
    ).fetchall()
    conn.close()
    return [
        {
            "id": row["motion_id"],
            "name": row["name"],
            "code": row["code"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def save_duet_motion_for_user(username: str, name: str, code: str) -> dict:
    normalized_name = _validate_duet_motion_name(name)
    if not isinstance(code, str) or len(code) > 20_000:
        raise HTTPException(
            status_code=400,
            detail="DUET motion code must be text no longer than 20,000 characters.",
        )
    try:
        commands = parse_duet_program(code)
    except DuetProgramValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if not commands:
        raise HTTPException(status_code=400, detail="Add a supported DUET command before saving.")

    conn = get_db_connection()
    existing_names = {
        row["name"].casefold()
        for row in conn.execute(
            "SELECT name FROM duet_motions WHERE username = ?",
            (username,),
        ).fetchall()
    }
    if normalized_name.casefold() in existing_names:
        conn.close()
        raise HTTPException(status_code=409, detail=f"A DUET motion named {normalized_name!r} already exists.")
    if len(existing_names) >= 50:
        conn.close()
        raise HTTPException(status_code=409, detail="The DUET motion library is limited to 50 items.")

    ascii_name = normalized_name.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_name).strip("_")[:30]
    if not slug or not slug[0].isalpha():
        slug = f"motion_{slug}" if slug else "motion"
    motion_id = f"{slug}_{uuid.uuid4().hex[:8]}"
    conn.execute(
        "INSERT INTO duet_motions (motion_id, username, name, code) VALUES (?, ?, ?, ?)",
        (motion_id, username, normalized_name, code.strip()),
    )
    conn.commit()
    row = conn.execute(
        """
        SELECT motion_id, name, code, created_at
        FROM duet_motions
        WHERE username = ? AND motion_id = ?
        """,
        (username, motion_id),
    ).fetchone()
    conn.close()
    return {
        "id": row["motion_id"],
        "name": row["name"],
        "code": row["code"],
        "created_at": row["created_at"],
    }


def list_robot_motion_recordings_for_user(
    username: str,
    controller_version: str | None = None,
) -> list[dict]:
    conn = get_db_connection()
    if controller_version:
        rows = conn.execute(
            """
            SELECT recording_id, name, frames, created_at, captured_at, controller_version, command, joint_names, capture_type, low_state_metadata, command_events
            FROM duet_arm_recordings
            WHERE username = ? AND controller_version = ?
            ORDER BY name COLLATE NOCASE, recording_id
            """,
            (username, controller_version),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT recording_id, name, frames, created_at, captured_at, controller_version, command, joint_names, capture_type, low_state_metadata, command_events
            FROM duet_arm_recordings
            WHERE username = ?
            ORDER BY name COLLATE NOCASE, recording_id
            """,
            (username,),
        ).fetchall()
    conn.close()
    return [
        {
            "id": row["recording_id"],
            "name": row["name"],
            "frames": json.loads(row["frames"]),
            "created_at": row["created_at"],
            "captured_at": row["captured_at"],
            "controller_version": row["controller_version"],
            "command": row["command"],
            "joint_names": json.loads(row["joint_names"]),
            "capture_type": row["capture_type"],
            "low_state_metadata": json.loads(row["low_state_metadata"]) or None,
            "command_events": json.loads(row["command_events"]) or [],
        }
        for row in rows
    ]


def list_duet_arm_recordings_for_user(username: str) -> list[dict]:
    return list_robot_motion_recordings_for_user(username, "duet")


def save_robot_motion_recording_for_user(
    username: str,
    name: str,
    controller_version: str,
    command: str,
    joint_names: list[str],
    frames: list[DuetArmRecordingFrame],
    captured_at: datetime | None = None,
    capture_type: str = "motion",
    low_state_metadata: G1LowStateCaptureMetadata | None = None,
    command_events: List[G1CommandEvent] | None = None,
) -> dict:
    normalized_name = _validate_duet_motion_name(name)
    if controller_version not in {"legacy", "duet"}:
        raise HTTPException(status_code=400, detail="Recording controller version is unsupported.")
    if capture_type not in {"motion", "position_calibration"}:
        raise HTTPException(status_code=400, detail="Recording capture type is unsupported.")
    expected_joint_names = (
        G1_JOINT_NAMES
        if capture_type == "position_calibration" or controller_version == "legacy"
        else DUET_ARM_JOINT_NAMES
    )
    if joint_names != list(expected_joint_names):
        raise HTTPException(status_code=400, detail="Recording joint names do not match the selected controller.")
    maximum_samples = 54001 if capture_type == "position_calibration" else 601
    maximum_duration = 1800 if capture_type == "position_calibration" else 30
    if not 2 <= len(frames) <= maximum_samples:
        raise HTTPException(
            status_code=400,
            detail=f"A {capture_type.replace('_', ' ')} recording must contain 2 to {maximum_samples} joint samples.",
        )

    expected_low_state_mapping = [
        {"joint_name": name, "motor_index": index}
        for name, index in JOINT_MOTOR_INDICES
    ]
    if low_state_metadata is not None:
        if controller_version != "legacy" or capture_type != "position_calibration":
            raise HTTPException(
                status_code=400,
                detail="Unitree LowState samples are supported only in Legacy position calibration recordings.",
            )
        supplied_mapping = [
            item.model_dump() for item in low_state_metadata.motor_joint_mapping
        ]
        if supplied_mapping not in ([], expected_low_state_mapping):
            raise HTTPException(status_code=400, detail="Unitree LowState joint-to-motor mapping is invalid.")
        if low_state_metadata.sample_count > 0 and supplied_mapping != expected_low_state_mapping:
            raise HTTPException(status_code=400, detail="Recorded Unitree LowState samples require a verified motor mapping.")

    normalized_command_events = []
    previous_event_index = 0
    for event in command_events or []:
        if (
            controller_version != "legacy"
            or capture_type != "position_calibration"
            or event.index <= previous_event_index
            or not isinstance(event.command.get("method"), str)
            or not event.command["method"]
            or event.started_at.tzinfo is None
            or event.completed_at.tzinfo is None
            or event.completed_at < event.started_at
        ):
            raise HTTPException(status_code=400, detail="Recording command-event timing or controller metadata is invalid.")
        previous_event_index = event.index
        normalized_command_events.append(event.model_dump(mode="json"))

    validated_frames = []
    low_state_sample_count = 0
    previous_time = -1.0
    pose_frame_id = None
    pose_base_frame = None
    for index, frame in enumerate(frames):
        if (
            not math.isfinite(frame.time)
            or frame.time < 0
            or frame.time > maximum_duration
            or frame.time <= previous_time
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Recording sample times must increase from zero and stay within "
                    f"{maximum_duration} seconds."
                ),
            )
        if len(frame.joints) != len(expected_joint_names) or any(
            not math.isfinite(value) for value in frame.joints
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Recording sample {index + 1} must contain "
                    f"{len(expected_joint_names)} finite joint positions."
                ),
            )
        validated_frames.append({
            "time": frame.time,
            "joints": frame.joints,
        })
        if frame.low_state is not None:
            if controller_version != "legacy" or capture_type != "position_calibration":
                raise HTTPException(
                    status_code=400,
                    detail="Unitree LowState samples are supported only in Legacy position calibration recordings.",
                )
            if low_state_metadata is None:
                raise HTTPException(
                    status_code=400,
                    detail="Unitree LowState samples require capture metadata.",
                )
            sample = frame.low_state
            if (
                sample.timestamp.tzinfo is None
                or sample.timestamp.utcoffset() is None
                or sample.motor_count != len(sample.motor_state)
                or [motor.index for motor in sample.motor_state] != list(range(sample.motor_count))
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"Position calibration sample {index + 1} has invalid Unitree LowState measurements.",
                )
            validated_frames[-1]["low_state"] = sample.model_dump(mode="json")
            low_state_sample_count += 1
        if capture_type == "position_calibration" and frame.pose is None:
            raise HTTPException(
                status_code=400,
                detail=f"Position calibration sample {index + 1} is missing its measured base pose.",
            )
        if frame.pose is not None:
            pose = frame.pose
            if (
                not all(math.isfinite(value) for value in (pose.x, pose.y, pose.z, pose.yaw_rad, pose.age_ms))
                or not 0 <= pose.age_ms <= 1000
                or pose.timestamp.tzinfo is None
                or pose.timestamp.utcoffset() is None
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_/]{0,127}", pose.frame_id)
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_/]{0,127}", pose.base_frame)
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"Recording sample {index + 1} has an invalid or stale base pose.",
                )
            if pose_frame_id is None:
                pose_frame_id = pose.frame_id
                pose_base_frame = pose.base_frame
            elif pose.frame_id != pose_frame_id or pose.base_frame != pose_base_frame:
                raise HTTPException(
                    status_code=400,
                    detail="A position calibration recording must use one consistent TF frame pair.",
                )
            validated_frames[-1]["pose"] = {
                "frame_id": pose.frame_id,
                "base_frame": pose.base_frame,
                "x": pose.x,
                "y": pose.y,
                "z": pose.z,
                "yaw_rad": pose.yaw_rad,
                "timestamp": pose.timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "age_ms": pose.age_ms,
                "source": pose.source,
            }
        previous_time = frame.time

    if low_state_metadata is not None:
        if low_state_sample_count != low_state_metadata.sample_count:
            raise HTTPException(
                status_code=400,
                detail="Unitree LowState metadata sample count does not match the recorded samples.",
            )
        expected_status = (
            "unavailable" if low_state_sample_count == 0
            else "partial" if low_state_metadata.failed_polls > 0
            else "recorded"
        )
        if low_state_metadata.status != expected_status:
            raise HTTPException(
                status_code=400,
                detail="Unitree LowState capture status does not match its recorded samples.",
            )

    if validated_frames[0]["time"] != 0:
        raise HTTPException(status_code=400, detail="The first recording sample must start at time zero.")
    capture_time = captured_at or datetime.now(timezone.utc)
    if capture_time.tzinfo is None or capture_time.utcoffset() is None:
        raise HTTPException(status_code=400, detail="Recording capture time must include a timezone.")
    captured_at_text = capture_time.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    conn = get_db_connection()
    existing_names = {
        row["name"].casefold()
        for row in conn.execute(
            "SELECT name FROM duet_arm_recordings WHERE username = ?",
            (username,),
        ).fetchall()
    }
    if normalized_name.casefold() in existing_names:
        conn.close()
        raise HTTPException(status_code=409, detail=f"A recorded motion named {normalized_name!r} already exists.")
    if len(existing_names) >= 50:
        conn.close()
        raise HTTPException(status_code=409, detail="The recorded motion library is limited to 50 items.")

    recording_id = f"capture_{uuid.uuid4().hex[:12]}"
    conn.execute(
        """
        INSERT INTO duet_arm_recordings
            (recording_id, username, name, frames, controller_version, command, joint_names, captured_at, capture_type, low_state_metadata, command_events)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            recording_id,
            username,
            normalized_name,
            json.dumps(validated_frames, separators=(",", ":"), allow_nan=False),
            controller_version,
            command,
            json.dumps(joint_names, separators=(",", ":")),
            captured_at_text,
            capture_type,
            json.dumps(
                {} if low_state_metadata is None else low_state_metadata.model_dump(mode="json"),
                separators=(",", ":"),
                allow_nan=False,
            ),
            json.dumps(normalized_command_events, separators=(",", ":"), allow_nan=False),
        ),
    )
    conn.commit()
    row = conn.execute(
        """
        SELECT recording_id, name, frames, created_at, captured_at, controller_version, command, joint_names, capture_type, low_state_metadata, command_events
        FROM duet_arm_recordings
        WHERE username = ? AND recording_id = ?
        """,
        (username, recording_id),
    ).fetchone()
    conn.close()
    return {
        "id": row["recording_id"],
        "name": row["name"],
        "frames": json.loads(row["frames"]),
        "created_at": row["created_at"],
        "captured_at": row["captured_at"],
        "controller_version": row["controller_version"],
        "command": row["command"],
        "joint_names": json.loads(row["joint_names"]),
        "capture_type": row["capture_type"],
        "low_state_metadata": json.loads(row["low_state_metadata"]) or None,
        "command_events": json.loads(row["command_events"]) or [],
    }


def save_duet_arm_recording_for_user(
    username: str,
    name: str,
    frames: list[DuetArmRecordingFrame],
) -> dict:
    return save_robot_motion_recording_for_user(
        username,
        name,
        "duet",
        "",
        list(DUET_ARM_JOINT_NAMES),
        frames,
    )


def delete_duet_arm_recording_for_user(username: str, recording_id: str) -> bool:
    conn = get_db_connection()
    result = conn.execute(
        "DELETE FROM duet_arm_recordings WHERE username = ? AND recording_id = ?",
        (username, recording_id),
    )
    conn.commit()
    deleted = result.rowcount > 0
    conn.close()
    return deleted


def expand_duet_motion_calls(code: str, username: str) -> str:
    if not isinstance(code, str) or len(code) > 20_000:
        raise DuetProgramValidationError("DUET program must be text no longer than 20,000 characters.")
    try:
        tree = ast.parse(code or "", mode="exec")
    except SyntaxError:
        return code

    class MotionExpander(ast.NodeTransformer):
        def visit_Expr(self, node):
            call = node.value
            if not (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "duet"
                and call.func.attr == "saved_motion"
            ):
                return self.generic_visit(node)
            if (
                len(call.args) != 1
                or call.keywords
                or not isinstance(call.args[0], ast.Constant)
                or not isinstance(call.args[0].value, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", call.args[0].value)
            ):
                raise DuetProgramValidationError(
                    f"Saved motion call on line {node.lineno} requires one valid motion ID."
                )
            motion_id = call.args[0].value
            conn = get_db_connection()
            motion = conn.execute(
                "SELECT code FROM duet_motions WHERE username = ? AND motion_id = ?",
                (username, motion_id),
            ).fetchone()
            if not motion:
                motion = conn.execute(
                    "SELECT code FROM starter_motions WHERE motion_id = ? AND controller_version = 'duet'",
                    (motion_id,),
                ).fetchone()
            conn.close()
            if not motion:
                raise DuetProgramValidationError(
                    f"Saved DUET motion {motion_id!r} is not available in this classroom."
                )
            try:
                saved_tree = ast.parse(motion["code"], mode="exec")
            except SyntaxError as error:
                raise DuetProgramValidationError("Saved DUET motion contains invalid syntax.") from error
            return self.visit(saved_tree).body

    expanded = MotionExpander().visit(tree)
    ast.fix_missing_locations(expanded)
    expanded_code = ast.unparse(expanded)
    if len(expanded_code) > 20_000:
        raise DuetProgramValidationError("Expanded DUET program exceeds 20,000 characters.")
    return expanded_code


def list_shared_starter_motions(*, published_only: bool = False) -> list[dict]:
    conn = get_db_connection()
    rows = conn.execute(
        """
        SELECT motion_id, name, controller_version, code, created_by, created_at, updated_at
        FROM starter_motions
        ORDER BY controller_version, name COLLATE NOCASE, motion_id
        """
    ).fetchall()
    conn.close()
    motions = []
    for row in rows:
        motion = {
            "id": row["motion_id"],
            "name": row["name"],
            "controller_version": row["controller_version"],
            "code": row["code"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        match = re.fullmatch(r"robot\.arm_motion\((\"[^\r\n]+\")\)", row["code"].strip())
        if match:
            try:
                workspace_id = json.loads(match.group(1))
                workspace = get_published_arm_workspace(workspace_id)
            except (json.JSONDecodeError, HTTPException):
                if published_only:
                    continue
                motions.append(motion)
                continue
            lifecycle = workspace.get("lifecycle", {})
            if (
                row["controller_version"] != "legacy"
                or lifecycle.get("published_command") != row["motion_id"]
            ):
                if published_only:
                    continue
            else:
                motion["arm_workspace"] = {
                    "id": workspace["id"],
                    "name": workspace["name"],
                    "motion_type": workspace.get("motion_type") or (
                        "pose" if len(workspace["keyframes"]) == 1 else "gesture"
                    ),
                    "pose_gesture_ready": (
                        isinstance(workspace.get("motion_type"), str)
                        and workspace.get("motion_type") in {"pose", "gesture"}
                        and isinstance(workspace.get("return_transition_seconds"), (int, float))
                        and not isinstance(workspace.get("return_transition_seconds"), bool)
                    ),
                    "gesture_repeat_ready": (
                        workspace.get("motion_type") == "gesture"
                        and (
                            (workspace.get("lifecycle") or {}).get("test_evidence") or {}
                        ).get("gesture_cycle_tested") is True
                    ),
                    "catalog_source": workspace.get("catalog_source"),
                    "keyframes": workspace["keyframes"],
                    "transitions": workspace.get("transitions"),
                    "return_transition_seconds": workspace.get("return_transition_seconds"),
                    "ending": workspace["ending"],
                }
        motions.append(motion)
    return motions


def expand_shared_motion_calls(code: str, controller_version: str) -> str:
    if not isinstance(code, str) or len(code) > 40_000:
        raise HTTPException(status_code=400, detail="Program must be text no longer than 40,000 characters.")
    if controller_version not in {"legacy", "duet"}:
        raise HTTPException(status_code=400, detail="Unsupported controller version.")

    def expand(source: str, stack: tuple[str, ...] = ()) -> str:
        lines = []
        for line_number, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if ".shared_motion(" not in stripped:
                lines.append(line)
                continue
            try:
                statement = ast.parse(stripped, mode="exec").body
            except SyntaxError as error:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid shared motion call on line {line_number}.",
                ) from error
            if (
                len(statement) != 1
                or not isinstance(statement[0], ast.Expr)
                or not isinstance(statement[0].value, ast.Call)
            ):
                raise HTTPException(status_code=400, detail=f"Invalid shared motion call on line {line_number}.")
            call = statement[0].value
            if (
                not isinstance(call.func, ast.Attribute)
                or not isinstance(call.func.value, ast.Name)
                or call.func.value.id != ("robot" if controller_version == "legacy" else "duet")
                or call.func.attr != "shared_motion"
                or len(call.args) != 1
                or call.keywords
                or not isinstance(call.args[0], ast.Constant)
                or not isinstance(call.args[0].value, str)
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"Shared motion call on line {line_number} requires one quoted motion ID.",
                )
            motion_id = call.args[0].value
            if motion_id in stack:
                raise HTTPException(status_code=400, detail="Shared motions may not call themselves recursively.")
            if len(stack) >= 5:
                raise HTTPException(status_code=400, detail="Shared motion calls may be nested at most five levels.")
            conn = get_db_connection()
            motion = conn.execute(
                "SELECT code, controller_version FROM starter_motions WHERE motion_id = ?",
                (motion_id,),
            ).fetchone()
            conn.close()
            if not motion or motion["controller_version"] != controller_version:
                raise HTTPException(
                    status_code=400,
                    detail=f"Shared motion {motion_id!r} is unavailable for {controller_version} mode.",
                )
            expanded_motion = expand(motion["code"], (*stack, motion_id))
            indentation = line[: len(line) - len(line.lstrip())]
            lines.extend(
                f"{indentation}{motion_line}" if motion_line else ""
                for motion_line in expanded_motion.splitlines()
            )
        expanded = "\n".join(lines)
        if len(expanded) > 40_000:
            raise HTTPException(status_code=400, detail="Expanded shared motions exceed 40,000 characters.")
        return expanded

    return expand(code)


def _validate_starter_motion_code(name: str, code: str, version: str, username: str) -> tuple[str, str]:
    normalized_name = name.strip() if isinstance(name, str) else ""
    if (
        not normalized_name
        or len(normalized_name) > 80
        or any(ord(character) < 32 or ord(character) == 127 for character in normalized_name)
    ):
        raise HTTPException(status_code=400, detail="Motion names must contain 1 to 80 printable characters.")
    if not isinstance(code, str) or not code.strip() or len(code) > 20_000:
        raise HTTPException(status_code=400, detail="Motion code must be non-empty text no longer than 20,000 characters.")
    try:
        expanded = expand_shared_motion_calls(code, version)
        if version == "duet":
            expanded = expand_duet_motion_calls(expanded, username)
            commands = parse_duet_program(expanded)
        else:
            commands = parse_robot_program(expanded)
    except (CommandValidationError, DuetProgramValidationError) as error:
        raise HTTPException(status_code=400, detail=f"Motion sequence is invalid: {error}") from error
    if not commands:
        raise HTTPException(status_code=400, detail="Add at least one supported motion command before saving.")
    return normalized_name, expanded.strip()


def create_shared_starter_motion(
    name: str,
    code: str,
    version: str,
    username: str,
) -> dict:
    normalized_name, expanded_code = _validate_starter_motion_code(name, code, version, username)
    motion_id = f"sm_{uuid.uuid4().hex}"
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO starter_motions (motion_id, name, controller_version, code, created_by)
            VALUES (?, ?, ?, ?, ?)
            """,
            (motion_id, normalized_name, version, expanded_code, username),
        )
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"A {version.upper()} starter motion named {normalized_name!r} already exists.",
        ) from error
    finally:
        conn.close()
    return next(motion for motion in list_shared_starter_motions() if motion["id"] == motion_id)


def save_unique_project_for_user(
    username: str,
    payload: dict,
    queue_item_id: Optional[str] = None,
) -> dict:
    base_name = (payload.get("name") or "Executed route").strip() or "Executed route"
    generated_code = _annotate_generated_code(payload.get("generatedCode", ""), payload)
    conn = get_db_connection()
    try:
        if queue_item_id:
            queue_row = conn.execute(
                "SELECT student, result_project_owner, result_project_name FROM queue WHERE id = ?",
                (queue_item_id,),
            ).fetchone()
            if not queue_row:
                raise HTTPException(status_code=404, detail="Queue item not found for project save.")
            if queue_row["student"] != username:
                raise HTTPException(status_code=403, detail="Executed project must be saved under its submitting student.")
            if queue_row["result_project_owner"] and queue_row["result_project_name"]:
                existing = get_project_for_user(queue_row["result_project_owner"], queue_row["result_project_name"])
                if existing:
                    return {**existing, "username": queue_row["result_project_owner"]}
        for suffix in range(1, 1000):
            candidate = base_name if suffix == 1 else f"{base_name} ({suffix})"
            try:
                conn.execute(
                    "INSERT INTO projects (username, name, scene_objects, planner_waypoints, generated_code, duet_code) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        username,
                        candidate,
                        json.dumps(payload.get("sceneObjects", [])),
                        json.dumps(payload.get("plannerWaypoints", [])),
                        generated_code,
                        payload.get("duetCode"),
                    ),
                )
                if queue_item_id:
                    conn.execute(
                        "UPDATE queue SET result_project_owner = ?, result_project_name = ? WHERE id = ?",
                        (username, candidate, queue_item_id),
                    )
                conn.commit()
                saved = get_project_for_user(username, candidate)
                return {**saved, "username": username}
            except sqlite3.IntegrityError:
                conn.rollback()
    finally:
        conn.close()
    raise HTTPException(status_code=409, detail="Could not generate a unique project name.")


def set_queue_item_status(item_id: str, status: str):
    conn = get_db_connection()
    conn.execute("UPDATE queue SET status = ? WHERE id = ?", (status, item_id))
    conn.commit()
    conn.close()


def set_queue_status_after_motion_error(item_id: str, error: HTTPException) -> None:
    current = next((item for item in list_queue_items() if item["id"] == item_id), None)
    if current and current["status"] == "paused":
        return
    set_queue_item_status(item_id, "queued" if error.status_code == 409 else "failed")


init_db()


def auth_required(authorization: Optional[str] = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid authorization header")
    token = authorization.split(" ", 1)[1].strip()
    user = get_user_from_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid token")
    return user


@app.get("/api/github-proxy")
async def github_proxy(url: Optional[str] = Query(None)):
    if not url:
        raise HTTPException(status_code=400, detail="Missing required query parameter: url")

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL must be a valid http(s) URL")

    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            response = await client.get(url)
            response.raise_for_status()
            return Response(
                content=response.content,
                media_type=response.headers.get("content-type", "application/octet-stream"),
                status_code=response.status_code,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch the target URL: {exc}") from exc


@app.post("/api/hf/text-to-motion")
async def hf_text_to_motion(request: HFTextMotionRequest, user: dict = Depends(auth_required)):
    token = os.getenv("HUGGINGFACE_API_TOKEN") or os.getenv("HF_TOKEN")
    model = os.getenv("HF_TEXT_TO_MOTION_MODEL", "HuggingFaceTB/SmolLM3-3B")
    if not token:
        raise HTTPException(status_code=503, detail="Hugging Face inference is not configured on the server")
    if not request.prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt is required")

    instruction = (
        "Convert the user's request into a short sequence using only G1-supported actions: "
        "walk forward or backward by steps or seconds, slow/fast walking, turn left/right, "
        "sidestep, wave, raise arms, kick, raise a knee, stand, square path, or zigzag. "
        "Do not suggest sitting, waiting, stopping, or lowering arms. Return only the sequence.\n"
        f"User request: {request.prompt.strip()}"
    )
    endpoint = f"https://router.huggingface.co/hf-inference/models/{model}"
    try:
        async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
            response = await client.post(
                endpoint,
                headers={"Authorization": f"Bearer {token}"},
                json={"inputs": instruction, "parameters": {"max_new_tokens": 120, "return_full_text": False}},
            )
        data = response.json()
        if response.status_code >= 400:
            detail = data.get("error", "Hugging Face inference failed") if isinstance(data, dict) else "Hugging Face inference failed"
            raise HTTPException(status_code=502, detail=detail)
        if isinstance(data, list) and data and isinstance(data[0], dict):
            generated_text = data[0].get("generated_text", "")
        elif isinstance(data, dict):
            generated_text = data.get("generated_text", "")
        else:
            generated_text = ""
        if not generated_text.strip():
            raise HTTPException(status_code=502, detail="Hugging Face returned no generated text")
        return {"model": model, "text": generated_text.strip()}
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Hugging Face request failed: {exc}") from exc


@app.post("/api/classroom/login")
def classroom_login(request: LoginRequest):
    normalized = request.username.strip()
    if not normalized:
        raise HTTPException(status_code=400, detail="Username is required")

    user = get_user_by_username(normalized)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Account not found. Choose Create Account to register a student account.",
        )

    if user["password"] != request.password:
        raise HTTPException(status_code=401, detail="Incorrect password")

    if request.role and user["role"] != request.role:
        raise HTTPException(status_code=403, detail="This account is not allowed to log in as that role")

    token = uuid.uuid4().hex
    SESSION_TOKENS[token] = normalized
    return {"token": token, "user": {"username": normalized, "role": user["role"]}}


@app.post("/api/classroom/register", status_code=201)
def classroom_register_student(request: CreateUserRequest):
    username, password = validate_account_credentials(request.username, request.password)
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO users (username, password, role) VALUES (?, ?, 'student')",
            (username, password),
        )
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise HTTPException(status_code=409, detail="Username already exists.") from error
    finally:
        conn.close()

    token = uuid.uuid4().hex
    SESSION_TOKENS[token] = username
    return {"token": token, "user": {"username": username, "role": "student"}}


@app.get("/api/classroom/me")
def classroom_me(user: dict = Depends(auth_required)):
    conn = get_db_connection()
    try:
        version = conn.execute(
            "SELECT revision FROM classroom_user_data_versions WHERE username = ?",
            (user["username"],),
        ).fetchone()
    finally:
        conn.close()
    return {
        "user": {"username": user["username"], "role": user["role"]},
        "data_revision": version["revision"] if version else 0,
    }


@app.get("/api/classroom/codes")
def classroom_codes(user: dict = Depends(auth_required)):
    codes = get_saved_codes_for_user(user["username"])
    return {
        "codes": codes,
        "starter_codes": get_starter_motion_codes(),
        "shared_motions": list_shared_starter_motions(published_only=True),
    }


@app.get("/api/classroom/projects")
def classroom_projects(user: dict = Depends(auth_required)):
    return {"projects": list_all_projects(user)}


@app.get("/api/classroom/projects/all")
def classroom_all_projects(user: dict = Depends(auth_required)):
    return {"projects": list_all_projects(user)}


@app.get("/api/classroom/project")
def classroom_project(
    user: dict = Depends(auth_required),
    name: str = "default",
    owner: Optional[str] = None,
):
    project_owner = owner or user["username"]
    project = get_project_for_user(project_owner, name)
    if (
        project
        and project["status"] != "approved"
        and project_owner != user["username"]
        and user["role"] != "teacher"
    ):
        raise HTTPException(status_code=404, detail="Project not found.")
    if project and project_owner != user["username"]:
        project["username"] = project_owner
    return {"project": project or {"name": name, "sceneObjects": [], "plannerWaypoints": [], "generatedCode": ""}}


@app.post("/api/classroom/project/save")
def save_project(user: dict = Depends(auth_required), request: ProjectSaveRequest = None):
    if not request:
        raise HTTPException(status_code=400, detail="Missing project payload")
    project = save_project_for_user(
        user["username"],
        request.model_dump(),
        status="private" if user["role"] == "student" else "approved",
    )
    return {"status": "saved", "project": project}


@app.post("/api/classroom/project/save-named")
def save_named_project_endpoint(
    request: NamedProjectSaveRequest,
    user: dict = Depends(auth_required),
):
    payload = request.model_dump(exclude={"project_id"}, exclude_none=True)
    _validated_project_snapshot(payload)
    project = save_named_project(
        user,
        payload,
        request.project_id,
    )
    return {
        "status": "pending" if project["status"] == "pending" else "saved",
        "project": project,
    }


@app.post("/api/classroom/project/{project_id}/approve")
def approve_project(project_id: int, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    result = conn.execute(
        "UPDATE projects SET status = 'approved', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (project_id,),
    )
    conn.commit()
    conn.close()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Project not found.")
    project = next(
        (entry for entry in list_all_projects(user) if entry["id"] == project_id),
        None,
    )
    return {"status": "approved", "project": project}


@app.post("/api/classroom/starter-motions")
def create_starter_motion(
    request: StarterMotionCreateRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    motion = create_shared_starter_motion(
        request.name,
        request.code,
        request.controller_version,
        user["username"],
    )
    return {"status": "saved", "motion": motion}


@app.put("/api/classroom/starter-motions/{motion_id}")
def update_starter_motion(
    motion_id: str,
    request: StarterMotionUpdateRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    existing = conn.execute(
        "SELECT controller_version FROM starter_motions WHERE motion_id = ?",
        (motion_id,),
    ).fetchone()
    conn.close()
    if not existing:
        raise HTTPException(status_code=404, detail="Starter motion not found.")
    name, code = _validate_starter_motion_code(
        request.name,
        request.code,
        existing["controller_version"],
        user["username"],
    )
    conn = get_db_connection()
    try:
        conn.execute(
            """
            UPDATE starter_motions
            SET name = ?, code = ?, updated_at = CURRENT_TIMESTAMP
            WHERE motion_id = ?
            """,
            (name, code, motion_id),
        )
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"A {existing['controller_version'].upper()} starter motion named {name!r} already exists.",
        ) from error
    finally:
        conn.close()
    motion = next(item for item in list_shared_starter_motions() if item["id"] == motion_id)
    return {"status": "saved", "motion": motion}


@app.post("/api/classroom/starter-motions/{motion_id}/duplicate")
def duplicate_starter_motion(
    motion_id: str,
    request: StarterMotionDuplicateRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    source = conn.execute(
        "SELECT name, code, controller_version FROM starter_motions WHERE motion_id = ?",
        (motion_id,),
    ).fetchone()
    conn.close()
    if not source:
        raise HTTPException(status_code=404, detail="Starter motion not found.")
    base_name = (request.name or f"{source['name']} copy").strip()
    for suffix in range(1, 1000):
        suffix_text = f" ({suffix})"
        candidate = base_name if suffix == 1 else f"{base_name[: 80 - len(suffix_text)]}{suffix_text}"
        try:
            motion = create_shared_starter_motion(
                candidate,
                source["code"],
                source["controller_version"],
                user["username"],
            )
            return {"status": "saved", "motion": motion}
        except HTTPException as error:
            if error.status_code != 409:
                raise
    raise HTTPException(status_code=409, detail="Could not generate a unique starter motion name.")


@app.delete("/api/classroom/starter-motions/{motion_id}")
def delete_starter_motion(motion_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    result = conn.execute("DELETE FROM starter_motions WHERE motion_id = ?", (motion_id,))
    conn.commit()
    conn.close()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Starter motion not found.")
    return {"status": "deleted", "id": motion_id}


@app.post("/api/classroom/project/save-execution")
def save_execution_project(
    user: dict = Depends(auth_required),
    request: ProjectSaveRequest = None,
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not request:
        raise HTTPException(status_code=400, detail="Missing executed project payload.")
    if request.plannerMode not in {"sensor_corrected", "autonomous"}:
        raise HTTPException(status_code=400, detail="Only completed sensor-corrected or autonomous routes can be auto-saved.")
    project = save_unique_project_for_user(user["username"], request.model_dump())
    return {"status": "saved", "project": project}


@app.post("/api/classroom/project/rename")
def rename_project(request: ProjectRenameRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    new_name = request.new_name.strip()
    if not new_name or len(new_name) > 120:
        raise HTTPException(status_code=400, detail="Project name must contain 1 to 120 characters.")
    conn = get_db_connection()
    try:
        existing = conn.execute(
            "SELECT generated_code FROM projects WHERE username = ? AND name = ?",
            (request.owner, request.name),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Project not found.")
        generated_code = existing["generated_code"] or ""
        metadata = _project_planner_metadata(generated_code)
        if metadata.get("plannerLabel"):
            clean_code = generated_code.split("\n", 1)[1] if "\n" in generated_code else ""
            metadata["plannerLabel"] = new_name
            generated_code = _annotate_generated_code(clean_code, metadata)
        cursor = conn.execute(
            "UPDATE projects SET name = ?, generated_code = ?, updated_at = CURRENT_TIMESTAMP WHERE username = ? AND name = ?",
            (new_name, generated_code, request.owner, request.name),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            raise HTTPException(status_code=404, detail="Project not found.")
        conn.execute(
            "UPDATE queue SET result_project_name = ? WHERE result_project_owner = ? AND result_project_name = ?",
            (new_name, request.owner, request.name),
        )
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise HTTPException(status_code=409, detail="A project with that name already exists for this owner.") from error
    finally:
        conn.close()
    project = get_project_for_user(request.owner, new_name)
    return {"status": "renamed", "project": {**project, "username": request.owner}}


@app.post("/api/classroom/project/delete")
def delete_project(request: ProjectDeleteRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    conn.execute(
        "UPDATE queue SET result_project_owner = NULL, result_project_name = NULL "
        "WHERE result_project_owner = ? AND result_project_name = ?",
        (request.owner, request.name),
    )
    result = conn.execute(
        "DELETE FROM projects WHERE username = ? AND name = ?",
        (request.owner, request.name),
    )
    conn.commit()
    conn.close()
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"status": "deleted", "owner": request.owner, "name": request.name}


@app.post("/api/classroom/save-code")
def save_code(user: dict = Depends(auth_required), request: SaveCodeRequest = None):
    if not request:
        raise HTTPException(status_code=400, detail="Missing code payload")
    upsert_program(user["username"], request.name, request.code)
    return {"status": "saved", "code": {"name": request.name, "code": request.code}}


@app.post("/api/classroom/submit-code")
def submit_code(user: dict = Depends(auth_required), request: QueueSubmissionRequest = None):
    if not request:
        raise HTTPException(status_code=400, detail="Missing code payload")
    planner_request = _validated_planner_request(request.planner_request)
    if planner_request is not None and request.controller_version != "legacy":
        raise HTTPException(
            status_code=400,
            detail="Path planner requests require the G1 SDK controller.",
        )
    project_snapshot = _validated_project_snapshot(request.project_snapshot)
    item = insert_queue_item(
        user["username"],
        request.name,
        request.code,
        request.controller_version,
        planner_request,
        project_snapshot,
    )
    return {"status": "submitted", "item": item}


def _validated_project_snapshot(value: Optional[dict]) -> Optional[dict]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Project snapshot must be an object.")
    allowed_fields = {
        "name",
        "sceneObjects",
        "plannerWaypoints",
        "generatedCode",
        "duetCode",
        "plannerMode",
        "plannerLabel",
        "plannerVariants",
        "selectedPlannerVariant",
    }
    if set(value) - allowed_fields:
        raise HTTPException(status_code=400, detail="Project snapshot contains unsupported fields.")
    if not isinstance(value.get("name", "default"), str) or len(value.get("name", "default")) > 120:
        raise HTTPException(status_code=400, detail="Project name is invalid.")
    scene_objects = value.get("sceneObjects", [])
    waypoints = value.get("plannerWaypoints", [])
    if not isinstance(scene_objects, list) or len(scene_objects) > 500 or any(not isinstance(item, dict) for item in scene_objects):
        raise HTTPException(status_code=400, detail="Project scene objects are invalid.")
    if not isinstance(waypoints, list) or len(waypoints) > 200 or any(not isinstance(item, dict) for item in waypoints):
        raise HTTPException(status_code=400, detail="Project planner waypoints are invalid.")
    for field in ("generatedCode", "duetCode", "plannerLabel"):
        field_value = value.get(field, "")
        if not isinstance(field_value, str) or len(field_value) > 40000:
            raise HTTPException(status_code=400, detail=f"Project {field} is invalid or too large.")
    mode = value.get("plannerMode")
    if mode is not None and (
        not isinstance(mode, str)
        or mode not in {"manual", "sensor_corrected", "autonomous"}
    ):
        raise HTTPException(status_code=400, detail="Project planner mode is invalid.")
    variants = value.get("plannerVariants", {})
    if not isinstance(variants, dict) or set(variants) - {"initial", "corrected", "final"}:
        raise HTTPException(status_code=400, detail="Project planner variants are invalid.")
    if any(not isinstance(code, str) or len(code) > 40000 for code in variants.values()):
        raise HTTPException(status_code=400, detail="Project planner variant code is invalid or too large.")
    selected_variant = value.get("selectedPlannerVariant")
    if selected_variant is not None and (
        not isinstance(selected_variant, str)
        or selected_variant not in {"initial", "corrected", "final"}
    ):
        raise HTTPException(status_code=400, detail="Project selected planner variant is invalid.")
    snapshot = {
        "name": value.get("name", "default"),
        "sceneObjects": scene_objects,
        "plannerWaypoints": waypoints,
        "generatedCode": value.get("generatedCode", ""),
        "duetCode": value.get("duetCode", ""),
        "plannerMode": mode,
        "plannerLabel": value.get("plannerLabel", ""),
        "plannerVariants": variants,
        "selectedPlannerVariant": selected_variant,
    }
    try:
        encoded_snapshot = json.dumps(snapshot, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Project snapshot must contain finite JSON values.") from error
    if len(encoded_snapshot) > 500000:
        raise HTTPException(status_code=400, detail="Project snapshot is too large.")
    return snapshot


def _validated_planner_request(value: Optional[dict]) -> Optional[dict]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail="Planner request must be an object.")
    mode = value.get("planner_mode")
    if not isinstance(mode, str) or mode not in {"manual", "sensor_corrected", "autonomous"}:
        raise HTTPException(status_code=400, detail="Planner request mode is invalid.")

    def validate_points(points, label, minimum=1, maximum=20, coordinate_limit=100.0):
        if not isinstance(points, list) or not minimum <= len(points) <= maximum:
            raise HTTPException(
                status_code=400,
                detail=f"{label} must contain between {minimum} and {maximum} points.",
            )
        normalized = []
        for index, point in enumerate(points):
            if not isinstance(point, dict):
                raise HTTPException(status_code=400, detail=f"{label} point {index + 1} is invalid.")
            coordinates = {}
            for axis in ("x", "y"):
                coordinate = point.get(axis)
                if (
                    isinstance(coordinate, bool)
                    or not isinstance(coordinate, (int, float))
                    or not math.isfinite(float(coordinate))
                    or abs(float(coordinate)) > coordinate_limit
                ):
                    raise HTTPException(
                        status_code=400,
                        detail=f"{label} point {index + 1} {axis} is outside the accepted finite coordinate range.",
                    )
                coordinates[axis] = float(coordinate)
            normalized.append(coordinates)
        return normalized

    planner_waypoints = value.get("planner_waypoints")
    if mode in {"manual", "sensor_corrected"}:
        planner_waypoints = validate_points(
            planner_waypoints,
            "Planner waypoints",
            minimum=2,
            coordinate_limit=10.0,
        )
    elif planner_waypoints is not None:
        planner_waypoints = (
            validate_points(
                planner_waypoints,
                "Planner waypoints",
                minimum=2,
                coordinate_limit=10.0,
            )
            if planner_waypoints
            else []
        )

    variants = value.get("route_variants", {})
    if not isinstance(variants, dict) or set(variants) - {"initial", "corrected", "final"}:
        raise HTTPException(status_code=400, detail="Planner route variants are invalid.")
    normalized_variants = {}
    for variant, code in variants.items():
        if not isinstance(code, str) or len(code) > 40000:
            raise HTTPException(status_code=400, detail=f"Planner {variant} code is invalid or too large.")
        normalized_variants[variant] = code

    navigation = value.get("navigation")
    normalized_navigation = None
    if mode == "autonomous":
        if not isinstance(navigation, dict):
            raise HTTPException(status_code=400, detail="Autonomous requests must include map goals.")
        map_id = navigation.get("map_id")
        version = navigation.get("version")
        frame_id = navigation.get("frame_id")
        nav_mode = navigation.get("planner_mode")
        if not all(isinstance(item, str) and item.strip() for item in (map_id, version, frame_id)):
            raise HTTPException(status_code=400, detail="Autonomous request map identity is incomplete.")
        if not isinstance(nav_mode, str) or nav_mode not in {"static", "live"}:
            raise HTTPException(status_code=400, detail="Autonomous request Nav2 mode is invalid.")
        if nav_mode != "live":
            raise HTTPException(
                status_code=400,
                detail="Autonomous obstacle-aware requests require Live adaptive Nav2.",
            )
        normalized_navigation = {
            "map_id": map_id.strip()[:128],
            "version": version.strip()[:128],
            "frame_id": frame_id.strip()[:128],
            "planner_mode": nav_mode,
            "waypoints": validate_points(
                navigation.get("waypoints"),
                "Autonomous map goals",
                coordinate_limit=1000.0,
            ),
        }

    selected_variant = value.get("selected_variant", "initial")
    if not isinstance(selected_variant, str) or selected_variant not in {"initial", "corrected", "final"}:
        raise HTTPException(status_code=400, detail="Selected planner variant is invalid.")
    label = value.get("planner_label", "")
    if not isinstance(label, str):
        raise HTTPException(status_code=400, detail="Planner label must be text.")
    return {
        "planner_mode": mode,
        "planner_label": label.strip()[:120],
        "planner_waypoints": planner_waypoints or [],
        "route_variants": normalized_variants,
        "selected_variant": selected_variant,
        "navigation": normalized_navigation,
    }


@app.get("/api/classroom/queue")
def queue_items(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return {"items": list_queue_items()}


@app.post("/api/classroom/run-next")
def run_next(request: QueueRunRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")

    if not _QUEUE_RUN_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A queued robot program is already running.")
    try:
        queue = list_queue_items()
        item = next((queued for queued in queue if queued["id"] == request.item_id), None)
        if not item or item["status"] not in {"queued", "completed", "paused", "failed"}:
            raise HTTPException(
                status_code=404,
                detail="The approved queue item is not waiting, paused, failed, or previously completed.",
            )
        planner_request = item.get("planner_request") or {}
        if planner_request.get("planner_mode") == "sensor_corrected":
            if item["controller_version"] != "legacy":
                raise HTTPException(status_code=409, detail="Sensor-corrected routes require the legacy G1 SDK.")
            set_queue_item_status(item["id"], "running")
            try:
                result = run_checkpointed_planner(
                    CheckpointedPlannerRequest(waypoints=planner_request.get("planner_waypoints") or []),
                    user,
                )
            except HTTPException as error:
                set_queue_status_after_motion_error(item["id"], error)
                raise
            snapshot = item.get("project_snapshot") or {}
            variants = planner_request.get("route_variants") or {}
            original_code = variants.get("initial") or item["code"]
            corrected_code = result.get("correctedCode")
            if result.get("status") == "completed" and isinstance(corrected_code, str) and corrected_code:
                project_label = (
                    snapshot.get("plannerLabel")
                    or planner_request.get("planner_label")
                    or snapshot.get("name")
                    or "Sensor-corrected route"
                )
                try:
                    saved_project = save_unique_project_for_user(
                        item["student"],
                        {
                            "name": project_label,
                            "sceneObjects": snapshot.get("sceneObjects", []),
                            "plannerWaypoints": planner_request.get("planner_waypoints", []),
                            "generatedCode": corrected_code,
                            "duetCode": snapshot.get("duetCode", ""),
                            "plannerMode": "sensor_corrected",
                            "plannerLabel": project_label,
                            "plannerVariants": {
                                "initial": original_code,
                                "corrected": corrected_code,
                                "final": corrected_code,
                            },
                            "selectedPlannerVariant": "corrected",
                        },
                        queue_item_id=item["id"],
                    )
                    result["saved_project"] = saved_project
                except (HTTPException, sqlite3.Error, TypeError, ValueError) as error:
                    result["saved_project_error"] = str(getattr(error, "detail", error))
            item["status"] = "paused" if result.get("status") == "stopped" else "completed"
            if result.get("saved_project"):
                item["result_project"] = result["saved_project"]
            set_queue_item_status(item["id"], item["status"])
            return {"status": item["status"], "item": item, "process": result}
        if planner_request.get("planner_mode") == "autonomous":
            navigation = planner_request.get("navigation") or {}
            if not navigation:
                raise HTTPException(status_code=409, detail="Autonomous request has no saved map goals.")
            set_queue_item_status(item["id"], "running")
            try:
                result = start_navigation(
                    NavigationStartRequest(
                        map_id=navigation["map_id"],
                        version=navigation["version"],
                        frame_id=navigation["frame_id"],
                        planner_mode=navigation["planner_mode"],
                        waypoints=navigation["waypoints"],
                        queue_item_id=item["id"],
                    ),
                    user,
                )
            except (HTTPException, KeyError) as error:
                status_code = error.status_code if isinstance(error, HTTPException) else 400
                set_queue_item_status(item["id"], "queued" if status_code == 409 else "failed")
                if isinstance(error, HTTPException):
                    raise
                raise HTTPException(status_code=400, detail="Autonomous request map goals are incomplete.") from error
            item["status"] = "completed" if result.get("status") == "completed" else "running"
            set_queue_item_status(item["id"], item["status"])
            return {"status": item["status"], "item": item, "operation": result}
        if item["controller_version"] not in {"legacy", "duet"}:
            raise HTTPException(status_code=409, detail="Queue item uses an unsupported robot controller.")
        set_queue_item_status(item["id"], "running")
        item["status"] = "running"
        try:
            if item["controller_version"] == "duet":
                with _MOTION_START_LOCK:
                    if active_navigation_operation() or active_lidar_scan() or robot_status().get("running"):
                        raise HTTPException(status_code=409, detail="Another robot operation currently owns motion.")
                    shared_code = expand_shared_motion_calls(item["code"], "duet")
                    expanded_code = expand_duet_motion_calls(shared_code, user["username"])
                    result = execute_duet_program(
                        expanded_code,
                        safe_mode=teacher_safe_mode_enabled(user["username"]),
                        safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
                    )
            else:
                with _MOTION_START_LOCK:
                    ensure_sdk_motion_available()
                    result = execute_robot_program(
                        expand_shared_motion_calls(item["code"], "legacy"),
                        arm_motion_provider=get_published_arm_workspace,
                        safe_mode=teacher_safe_mode_enabled(user["username"]),
                        safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
                    )
        except HTTPException as error:
            set_queue_status_after_motion_error(item["id"], error)
            raise
        except DuetProgramValidationError as error:
            set_queue_item_status(item["id"], "failed")
            raise HTTPException(status_code=400, detail=str(error)) from error
        except DuetControllerError as error:
            set_queue_item_status(item["id"], "queued")
            raise HTTPException(status_code=503, detail=str(error)) from error
        item["status"] = "paused" if result.get("status") == "stopped" else "completed"
        set_queue_item_status(item["id"], item["status"])
        return {"status": item["status"], "item": item, "process": result}
    finally:
        _QUEUE_RUN_LOCK.release()


@app.post("/api/classroom/stop-current")
def stop_current(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    ensure_sdk_motion_available()
    result = stop_robot()
    if result["status"] == "stopping":
        queue = list_queue_items()
        for item in reversed(queue):
            if item["status"] == "running":
                set_queue_item_status(item["id"], "paused")
                break
        return {"status": "paused"}
    return {"status": "no_process_running"}


@app.post("/api/classroom/delete-item/{item_id}")
def delete_item(item_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not delete_queue_item_by_id(item_id):
        raise HTTPException(status_code=404, detail="Queue item not found")
    return {"status": "deleted", "id": item_id}


@app.post("/api/classroom/clear-queue")
def clear_queue(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    deleted_count = clear_queue_items()
    remaining_items = list_queue_items()
    return {
        "status": "cleared",
        "deleted": deleted_count,
        "remaining": remaining_items,
    }


@app.get("/api/g1-model")
def g1_model_info():
    if not os.path.exists(G1_URDF_PATH):
        raise HTTPException(status_code=404, detail="G1 URDF not found")

    with open(G1_URDF_PATH, "r", encoding="utf-8") as urdf_file:
        urdf_text = urdf_file.read()

    cleaned_urdf = re.sub(r'<!--.*?-->', '', urdf_text, flags=re.DOTALL)
    joint_blocks = re.findall(r'<joint\b[^>]*>.*?</joint>', cleaned_urdf, flags=re.DOTALL)
    joint_details = []
    for block in joint_blocks:
        name_match = re.search(r'<joint\s+name="([^"]+)"', block)
        type_match = re.search(r'<joint\s+[^>]*type="([^"]+)"', block)
        if not name_match:
            continue
        joint_details.append({
            "name": name_match.group(1),
            "type": type_match.group(1) if type_match else "fixed",
            "parent": re.search(r'<parent\s+link="([^"]+)"', block).group(1) if re.search(r'<parent\s+link="([^"]+)"', block) else None,
            "child": re.search(r'<child\s+link="([^"]+)"', block).group(1) if re.search(r'<child\s+link="([^"]+)"', block) else None,
            "axis": re.search(r'<axis\s+xyz="([^"]+)"', block).group(1) if re.search(r'<axis\s+xyz="([^"]+)"', block) else "0 0 0",
            "origin": re.search(r'<origin\s+xyz="([^"]+)"', block).group(1) if re.search(r'<origin\s+xyz="([^"]+)"', block) else "0 0 0",
        })

    all_joints = [joint["name"] for joint in joint_details if not joint["name"].startswith("floating_")]
    revolute_joints = [joint["name"] for joint in joint_details if joint["type"] == "revolute" and not joint["name"].startswith("floating_")]
    fixed_joints = [joint["name"] for joint in joint_details if joint["type"] == "fixed" and not joint["name"].startswith("floating_")]
    links = re.findall(r'<link\s+name="([^"]+)"', cleaned_urdf)

    return {
        "robotType": "Unitree G1",
        "source": "URDF",
        "sourceFile": "g1_23dof.urdf.txt",
        "baseLink": "pelvis" if "pelvis" in links else (links[0] if links else "pelvis"),
        "jointCount": len(revolute_joints),
        "joints": revolute_joints,
        "revoluteJoints": revolute_joints,
        "fixedJoints": fixed_joints,
        "allJoints": all_joints,
        "links": links,
        "jointDetails": joint_details,
    }


@app.get("/g1_23dof.urdf.txt")
def serve_g1_urdf():
    return FileResponse(G1_URDF_PATH)


@app.get("/api/classroom/status")
def classroom_status(user: dict = Depends(auth_required)):
    queue = list_queue_items()
    if robot_status()["running"]:
        return {"status": "running", "queue_length": len(queue)}
    return {"status": "idle", "queue_length": len(queue)}


@app.get("/api/classroom/users")
def classroom_users(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return {"users": list_users()}


@app.post("/api/classroom/users", status_code=201)
def classroom_create_user(
    request: CreateUserRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if request.role not in {"student", "teacher"}:
        raise HTTPException(status_code=400, detail="Account role must be student or teacher.")
    username, password = validate_account_credentials(request.username, request.password)
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO users (username, password, role) VALUES (?, ?, ?)",
            (username, password, request.role),
        )
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise HTTPException(status_code=409, detail="Username already exists.") from error
    finally:
        conn.close()
    return {"status": "created", "user": {"username": username, "role": request.role}}


@app.get("/api/classroom/groups")
def classroom_groups(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _migrate_legacy_guest_group(conn)
        conn.commit()
        groups = conn.execute(
            "SELECT group_number, name, created_at FROM classroom_groups ORDER BY group_number"
        ).fetchall()
        return {
            "groups": [
                {
                    "group_number": row["group_number"],
                    "name": row["name"],
                    "created_at": row["created_at"],
                    "accounts": _classroom_group_credentials(conn, row["group_number"]),
                }
                for row in groups
            ]
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/api/classroom/groups")
def classroom_create_group(
    request: ClassroomGroupRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not 1 <= request.size <= 99:
        raise HTTPException(status_code=400, detail="Class size must be from 1 to 99.")

    name = request.name.strip()
    if len(name) > 60 or any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise HTTPException(status_code=400, detail="Class names must be at most 60 printable characters.")

    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _migrate_legacy_guest_group(conn)
        occupied = {
            row["group_number"]
            for row in conn.execute("SELECT group_number FROM classroom_groups").fetchall()
        }
        group_number = 1
        while group_number in occupied:
            group_number += 1
        group_name = name or f"Class {group_number}"
        conn.execute(
            "INSERT INTO classroom_groups (group_number, name) VALUES (?, ?)",
            (group_number, group_name),
        )

        accounts = []
        for account_number in range(1, request.size + 1):
            username = f"{group_number}{account_number:02d}"
            existing = conn.execute(
                "SELECT role FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if existing:
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot create this class: username {username} already exists outside a class group.",
                )
            password = _classroom_group_password(conn, account_number)
            conn.execute(
                "INSERT INTO users (username, password, role) VALUES (?, ?, 'student')",
                (username, password),
            )
            conn.execute(
                """
                INSERT INTO classroom_group_members (username, group_number, account_number)
                VALUES (?, ?, ?)
                """,
                (username, group_number, account_number),
            )
            accounts.append({
                "username": username,
                "password": password,
                "account_number": account_number,
            })
        conn.commit()
        return {
            "status": "created",
            "group": {
                "group_number": group_number,
                "name": group_name,
                "accounts": accounts,
            },
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.put("/api/classroom/groups/{group_number}")
def classroom_rename_group(
    group_number: int,
    request: ClassroomGroupRenameRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    name = request.name.strip()
    if not name or len(name) > 60 or any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise HTTPException(status_code=400, detail="Class names must contain 1 to 60 printable characters.")
    conn = get_db_connection()
    try:
        result = conn.execute(
            "UPDATE classroom_groups SET name = ? WHERE group_number = ?",
            (name, group_number),
        )
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Class not found.")
        conn.commit()
    finally:
        conn.close()
    return {"status": "renamed", "group_number": group_number, "name": name}


def _reset_classroom_group_data(group_number: int, remove_accounts: bool = False):
    _QUEUE_RUN_LOCK.acquire()
    conn = None
    deleted_counts = {}
    try:
        conn = get_db_connection()
        conn.execute("BEGIN IMMEDIATE")
        group = conn.execute(
            "SELECT name FROM classroom_groups WHERE group_number = ?",
            (group_number,),
        ).fetchone()
        if not group:
            raise HTTPException(status_code=404, detail="Class not found.")
        usernames = tuple(
            row["username"]
            for row in conn.execute(
                "SELECT username FROM classroom_group_members WHERE group_number = ?",
                (group_number,),
            ).fetchall()
        )
        if not usernames:
            if remove_accounts:
                conn.execute(
                    "DELETE FROM classroom_groups WHERE group_number = ?",
                    (group_number,),
                )
                conn.commit()
                return {
                    "status": "deleted",
                    "group_number": group_number,
                    "accounts": 0,
                    "deleted": {},
                    "total_deleted": 0,
                }
            return {
                "status": "cleared",
                "group_number": group_number,
                "accounts": 0,
                "deleted": {},
                "total_deleted": 0,
            }
        placeholders = ",".join("?" for _ in usernames)
        running_queue_item = conn.execute(
            f"SELECT student FROM queue WHERE student IN ({placeholders}) AND status = 'running' LIMIT 1",
            usernames,
        ).fetchone()
        active_navigation = conn.execute(
            f"""
            SELECT username FROM navigation_operations
            WHERE username IN ({placeholders}) AND status IN (
                {",".join("?" for _ in _NAVIGATION_ACTIVE_STATES)}
            ) LIMIT 1
            """,
            (*usernames, *_NAVIGATION_ACTIVE_STATES),
        ).fetchone()
        active_scan = conn.execute(
            f"SELECT username FROM lidar_scans WHERE username IN ({placeholders}) AND status = 'scanning' LIMIT 1",
            usernames,
        ).fetchone()
        if running_queue_item or active_navigation or active_scan:
            raise HTTPException(
                status_code=409,
                detail=f"An account in {group['name']} owns an active queue or robot operation; wait for it to finish before clearing class data.",
            )

        for table, owner_column in (
            ("programs", "username"),
            ("projects", "username"),
            ("queue", "student"),
            ("navigation_operations", "username"),
            ("lidar_scans", "username"),
            ("duet_motions", "username"),
        ):
            cursor = conn.execute(
                f"DELETE FROM {table} WHERE {owner_column} IN ({placeholders})",
                usernames,
            )
            deleted_counts[table] = cursor.rowcount
        conn.executemany(
            """
            INSERT INTO classroom_user_data_versions (username, revision)
            VALUES (?, 1)
            ON CONFLICT(username) DO UPDATE SET revision = revision + 1
            """,
            ((username,) for username in usernames),
        )
        if remove_accounts:
            conn.execute(
                f"UPDATE shared_lidar_map SET published_by = 'deleted account' WHERE published_by IN ({placeholders})",
                usernames,
            )
            conn.execute(
                f"DELETE FROM users WHERE username IN ({placeholders})",
                usernames,
            )
            conn.execute(
                "DELETE FROM classroom_group_members WHERE group_number = ?",
                (group_number,),
            )
            conn.execute(
                "DELETE FROM classroom_groups WHERE group_number = ?",
                (group_number,),
            )
        conn.commit()
    except Exception:
        if conn is not None:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()
        _QUEUE_RUN_LOCK.release()

    revoked_usernames = set(usernames)
    for token, token_username in list(SESSION_TOKENS.items()):
        if token_username in revoked_usernames:
            SESSION_TOKENS.pop(token, None)

    return {
        "status": "deleted" if remove_accounts else "cleared",
        "group_number": group_number,
        "accounts": len(usernames),
        "deleted": deleted_counts,
        "total_deleted": sum(deleted_counts.values()),
    }


@app.post("/api/classroom/groups/{group_number}/clear-data")
def classroom_clear_group_data(
    group_number: int,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return _reset_classroom_group_data(group_number)


@app.delete("/api/classroom/groups/{group_number}")
def classroom_delete_group(
    group_number: int,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return _reset_classroom_group_data(group_number, remove_accounts=True)


@app.delete("/api/classroom/users/{username}")
def classroom_delete_user(username: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    delete_user_account(username, user["username"])
    return {"status": "deleted", "username": username}


@app.post("/api/run")
def run_code(request: CodeRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Another robot operation is active; wait for it to finish before starting this program.",
        )
    try:
        ensure_sdk_motion_available()
        return execute_robot_program(
            expand_shared_motion_calls(request.code, "legacy"),
            arm_motion_provider=get_published_arm_workspace,
            safe_mode=teacher_safe_mode_enabled(user["username"]),
            safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
            prepare_locomotion=request.prepare_locomotion,
            include_command_events=request.include_command_events,
        )
    finally:
        try:
            stop_low_state_subscriber()
        finally:
            _MOTION_START_LOCK.release()


def _checkpoint_localization() -> dict:
    snapshot = navigation_bridge_status()
    localization = snapshot.get("localization")
    if not isinstance(localization, dict) or localization.get("ready") is not True:
        raise HTTPException(status_code=503, detail="Fresh robot localization is required at every planner checkpoint.")
    if snapshot.get("pointcloudReady") is not True:
        raise HTTPException(status_code=503, detail="Fresh LiDAR data is required at every planner checkpoint.")
    if not isinstance(snapshot.get("estop"), dict) or snapshot["estop"].get("ready") is not True:
        raise HTTPException(status_code=503, detail="Fresh emergency-stop health is required for checkpointed motion.")
    if not isinstance(snapshot.get("robotHealth"), dict) or snapshot["robotHealth"].get("ready") is not True:
        raise HTTPException(status_code=503, detail="Fresh robot-link health is required for checkpointed motion.")
    pose = localization.get("pose")
    if not isinstance(pose, dict):
        raise HTTPException(status_code=503, detail="Robot localization did not report a pose.")
    try:
        x, y, yaw = (float(pose[key]) for key in ("x", "y", "yaw_rad"))
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(status_code=503, detail="Robot localization pose is incomplete.") from error
    if not all(math.isfinite(value) for value in (x, y, yaw)):
        raise HTTPException(status_code=503, detail="Robot localization pose is not finite.")
    frame_id = localization.get("frame_id")
    if not isinstance(frame_id, str) or not frame_id.strip():
        raise HTTPException(status_code=503, detail="Robot localization frame is missing.")
    return {"x": x, "y": y, "yaw_rad": yaw, "frame_id": frame_id}


def _sdk_commands_to_pose(current: dict, target: dict) -> list[str]:
    dx = target["x"] - current["x"]
    dy = target["y"] - current["y"]
    distance = math.hypot(dx, dy)
    if distance > 3.0:
        raise HTTPException(status_code=400, detail="Checkpoint spacing exceeds the 3 m SDK correction envelope.")
    if distance <= 0.04:
        return []
    target_yaw = math.atan2(dy, dx)
    turn = (target_yaw - current["yaw_rad"] + math.pi) % (2 * math.pi) - math.pi
    commands = []
    if abs(turn) >= math.radians(5):
        commands.append(
            f'robot.turn("{"left" if turn > 0 else "right"}", {math.degrees(abs(turn)):.2f})'
        )
    remaining = distance / 0.4
    while remaining > 0.001:
        duration = min(10.0, remaining)
        if duration < 0.1:
            break
        commands.append(f"robot.walktime({duration:.3f})")
        remaining -= duration
    return commands


@app.post("/api/planner/checkpointed-run")
def run_checkpointed_planner(
    request: CheckpointedPlannerRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    safe_mode = teacher_safe_mode_enabled(user["username"])
    if os.getenv("G1_SDK_CHECKPOINTED_PLANNER_ENABLED", "").strip() != "1":
        raise HTTPException(
            status_code=503,
            detail="Checkpointed SDK planning is deployment-disabled until supervised SDK ownership and localization are commissioned.",
        )
    if os.getenv("G1_SDK_CHECKPOINTED_PLANNER_OWNER_CONFIRMED", "").strip() != "1":
        raise HTTPException(
            status_code=503,
            detail="SDK locomotion ownership has not been explicitly commissioned for checkpointed planning.",
        )
    if not 2 <= len(request.waypoints) <= 20:
        raise HTTPException(status_code=400, detail="Checkpointed routes require 2 to 20 waypoints.")
    targets = []
    for index, waypoint in enumerate(request.waypoints):
        if not isinstance(waypoint, dict):
            raise HTTPException(status_code=400, detail=f"Waypoint {index + 1} is invalid.")
        values = []
        for axis in ("x", "y"):
            value = waypoint.get(axis)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise HTTPException(status_code=400, detail=f"Waypoint {index + 1} {axis} must be finite.")
            if not -10 <= float(value) <= 10:
                raise HTTPException(status_code=400, detail=f"Waypoint {index + 1} {axis} must be between -10 and 10 m.")
            values.append(float(value))
        targets.append({"x": values[0], "y": values[1]})

    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting or running.")
    executed_code = []
    checkpoints = []
    try:
        ensure_sdk_motion_available()
        status = robot_status()
        if status.get("sdkAvailable") is not True:
            raise HTTPException(status_code=409, detail="Connect the G1 SDK before running a checkpointed path.")
        if status.get("running"):
            raise HTTPException(status_code=409, detail="An SDK program is already running.")

        clear_robot_stop_request()
        start = _checkpoint_localization()
        cosine = math.cos(start["yaw_rad"])
        sine = math.sin(start["yaw_rad"])
        world_targets = [
            {
                "x": start["x"] + point["x"] * cosine - point["y"] * sine,
                "y": start["y"] + point["x"] * sine + point["y"] * cosine,
            }
            for point in targets
        ]
        stand = execute_robot_program(
            "robot.stand()",
            reset_stop_request=False,
            clear_stop_request=False,
            safe_mode=safe_mode,
            safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
        )
        executed_code.append("robot.stand()")
        if stand.get("status") != "completed":
            raise HTTPException(status_code=502, detail="SDK did not confirm the initial stand command.")

        for index, target in enumerate(world_targets):
            reached = False
            for correction_index in range(2):
                current = _checkpoint_localization()
                if current["frame_id"] != start["frame_id"]:
                    raise HTTPException(status_code=503, detail="Localization frame changed during the SDK path.")
                commands = _sdk_commands_to_pose(current, target)
                if commands:
                    result = execute_robot_program(
                        "\n".join(commands),
                        reset_stop_request=False,
                        clear_stop_request=False,
                        safe_mode=safe_mode,
                        safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
                    )
                    if result.get("status") != "completed":
                        raise HTTPException(status_code=502, detail=f"SDK did not complete waypoint {index + 1}.")
                    executed_code.extend(commands)
                measured = _checkpoint_localization()
                if measured["frame_id"] != start["frame_id"]:
                    raise HTTPException(status_code=503, detail="Localization frame changed during the SDK path.")
                error = math.hypot(target["x"] - measured["x"], target["y"] - measured["y"])
                checkpoints.append({
                    "waypoint": index + 1,
                    "correction": correction_index + 1,
                    "target": target,
                    "measured": measured,
                    "error_m": round(error, 3),
                })
                if error <= 0.25:
                    reached = True
                    break
            if not reached:
                raise HTTPException(
                    status_code=409,
                    detail=f"Waypoint {index + 1} was not reached within 0.25 m after one SDK correction; route stopped.",
                )
        stand = execute_robot_program(
            "robot.stand()",
            reset_stop_request=False,
            clear_stop_request=False,
            safe_mode=safe_mode,
            safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
        )
        executed_code.append("robot.stand()")
        if stand.get("status") != "completed":
            raise HTTPException(status_code=502, detail="SDK did not confirm the final stand command.")
        return {
            "status": "completed",
            "initialPose": start,
            "checkpoints": checkpoints,
            "correctedCode": "\n".join(executed_code),
            "physicalMotionVerified": False,
        }
    except HTTPException:
        raise
    except NavigationBridgeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    finally:
        clear_robot_stop_request()
        _MOTION_START_LOCK.release()

@app.post("/api/robot/connect")
def robot_connect(request: ConnectRobotRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    with _MOTION_START_LOCK:
        ensure_sdk_motion_available()
        return connect_robot(request.interface or os.getenv("UNITREE_INTERFACE", "eth0"))


@app.post("/api/robot/mode-transition")
def robot_mode_transition(
    request: LegacyModeTransitionRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot operation is active.")
    try:
        ensure_sdk_motion_available()
        return send_legacy_mode_input(request.mode, request.operator_confirmed_stable)
    finally:
        _MOTION_START_LOCK.release()


@app.get("/api/robot/status")
def get_robot_status(response: Response, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    response.headers["Cache-Control"] = "no-store, max-age=0"
    status = robot_status()
    if not status["sdkAvailable"]:
        return status
    return {**status, "distanceSensor": distance_sensor_status()}


@app.get("/api/robot/low-state")
def get_robot_low_state(response: Response, user: dict = Depends(auth_required)):
    _require_teacher(user)
    response.headers["Cache-Control"] = "no-store, no-cache, max-age=0"
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="LowState telemetry is paused during a robot operation.")
    try:
        return robot_low_state()
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/robot/calibration-load-test")
def calibration_load_test(
    request: CalibrationLoadTestRequest,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    if not request.confirm_stationary:
        raise HTTPException(
            status_code=400,
            detail="Confirm the robot is stationary before running this no-motion diagnostic.",
        )
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot operation is active.")
    try:
        ensure_sdk_motion_available()
        status = robot_status()
        if not status.get("sdkAvailable"):
            raise HTTPException(status_code=409, detail="Connect the Legacy SDK before running this diagnostic.")
        if (
            status.get("running")
            or active_navigation_operation()
            or active_lidar_scan()
        ):
            raise HTTPException(status_code=409, detail="Finish all robot motion and scans before running this diagnostic.")

        def timed_sensor_read(reader, reader_user):
            started_at = time.perf_counter()
            try:
                return reader(Response(), reader_user), None, (time.perf_counter() - started_at) * 1000
            except HTTPException as error:
                return None, str(error.detail), (time.perf_counter() - started_at) * 1000

        def summarize_sensor(samples):
            ordered_latencies = sorted(samples["latencies_ms"])
            if ordered_latencies:
                p95_index = max(0, math.ceil(len(ordered_latencies) * 0.95) - 1)
                latency_summary = {
                    "p50_ms": round(ordered_latencies[(len(ordered_latencies) - 1) // 2], 2),
                    "p95_ms": round(ordered_latencies[p95_index], 2),
                    "max_ms": round(ordered_latencies[-1], 2),
                }
            else:
                latency_summary = {"p50_ms": None, "p95_ms": None, "max_ms": None}
            return {
                "successful": samples["successful"],
                "failed": samples["failed"],
                "last_error": samples["last_error"],
                **latency_summary,
            }

        baseline_probe = probe_locomotion_fsm()
        duration_seconds = _CALIBRATION_LOAD_TEST_DURATION_SECONDS
        sample_hz = float(request.sample_hz)
        sample_interval = 1.0 / sample_hz
        low_state_interval = _CALIBRATION_LOAD_TEST_LOW_STATE_INTERVAL_SECONDS
        sensor_samples = {
            "pose": {"successful": 0, "failed": 0, "last_error": None, "latencies_ms": []},
            "joint_state": {"successful": 0, "failed": 0, "last_error": None, "latencies_ms": []},
        }
        low_state_samples = {"available": 0, "failed": 0, "latest_age_ms": None, "last_error": None}
        sample_count = 0
        started_at = time.perf_counter()
        deadline = started_at + duration_seconds
        next_sample_at = started_at
        next_low_state_at = started_at
        under_load_probe_future = None
        probe_at = started_at + min(1.0, duration_seconds / 2)

        with ThreadPoolExecutor(max_workers=3) as executor:
            while time.perf_counter() < deadline:
                now = time.perf_counter()
                if under_load_probe_future is None and now >= probe_at:
                    under_load_probe_future = executor.submit(probe_locomotion_fsm)
                if now < next_sample_at:
                    time.sleep(min(next_sample_at - now, deadline - now))
                    continue
                if now >= next_low_state_at:
                    low_state = robot_low_state()
                    if low_state.get("status") == "available":
                        low_state_samples["available"] += 1
                        low_state_samples["latest_age_ms"] = low_state.get("age_ms")
                        low_state_samples["last_error"] = None
                    else:
                        low_state_samples["failed"] += 1
                        low_state_samples["last_error"] = low_state.get("reason")
                    next_low_state_at = now + low_state_interval

                pose_future = executor.submit(timed_sensor_read, get_robot_pose, user)
                joint_future = executor.submit(timed_sensor_read, get_robot_joint_state, user)
                for sensor_name, future in (
                    ("pose", pose_future),
                    ("joint_state", joint_future),
                ):
                    payload, error, elapsed_ms = future.result()
                    sensor = sensor_samples[sensor_name]
                    sensor["latencies_ms"].append(elapsed_ms)
                    if error:
                        sensor["failed"] += 1
                        sensor["last_error"] = error
                    else:
                        sensor["successful"] += 1
                        sensor["last_error"] = None
                sample_count += 1
                next_sample_at += sample_interval
                now = time.perf_counter()
                if next_sample_at <= now:
                    next_sample_at = now + sample_interval

            actual_duration = time.perf_counter() - started_at
            if under_load_probe_future is None:
                under_load_probe_future = executor.submit(probe_locomotion_fsm)
            under_load_probe = under_load_probe_future.result()

        has_failures = (
            baseline_probe.get("status") != "ok"
            or under_load_probe.get("status") != "ok"
            or any(sensor["failed"] for sensor in sensor_samples.values())
            or low_state_samples["failed"] > 0
        )
        return {
            "status": "completed_with_errors" if has_failures else "completed",
            "movement_commands_sent": 0,
            "requested_sample_hz": sample_hz,
            "duration_seconds": round(actual_duration, 2),
            "sample_cycles": sample_count,
            "observed_sample_hz": round(sample_count / actual_duration, 2) if actual_duration else 0,
            "sensors": {
                "pose": summarize_sensor(sensor_samples["pose"]),
                "joint_state": summarize_sensor(sensor_samples["joint_state"]),
                "low_state": low_state_samples,
            },
            "fsm_probe_before": baseline_probe,
            "fsm_probe_under_load": under_load_probe,
        }
    finally:
        try:
            stop_low_state_subscriber()
        finally:
            _MOTION_START_LOCK.release()


def _normalize_arm_workspace_ending(workspace: dict) -> None:
    if not isinstance(workspace, dict):
        return
    ending = workspace.get("ending")
    if not isinstance(ending, dict):
        return
    if ending.get("behavior") == "return_to_start" and workspace.get("keyframes"):
        final_keyframe = workspace["keyframes"][-1]
        legacy_hold = ending.get("return_seconds")
        if (
            isinstance(legacy_hold, (int, float))
            and not isinstance(legacy_hold, bool)
            and math.isfinite(float(legacy_hold))
            and 0 <= float(legacy_hold) <= 3600
        ):
            current_hold = final_keyframe.get("hold_seconds")
            if (
                isinstance(current_hold, (int, float))
                and not isinstance(current_hold, bool)
                and math.isfinite(float(current_hold))
                and 0 <= float(current_hold) <= 3600
            ):
                final_keyframe["hold_seconds"] = max(float(current_hold), float(legacy_hold))
    workspace["ending"] = {"behavior": "release_in_final"}


def _normalize_arm_workspace_type(workspace: dict) -> None:
    if not isinstance(workspace, dict):
        return
    motion_type = workspace.get("motion_type")
    if motion_type is None:
        keyframes = workspace.get("keyframes")
        workspace["motion_type"] = "pose" if isinstance(keyframes, list) and len(keyframes) == 1 else "gesture"
    keyframes = workspace.get("keyframes")
    if isinstance(keyframes, list) and keyframes:
        final_target = keyframes[-1].get("target_rad") if isinstance(keyframes[-1], dict) else None
        if isinstance(final_target, (list, tuple)) and len(final_target) == len(DEFAULT_ARM_POSE_RAD):
            minimum = max(
                CONTROL_PERIOD_SECONDS,
                max(
                    abs(float(value) - default_value)
                    for value, default_value in zip(final_target, DEFAULT_ARM_POSE_RAD)
                ) / MAX_JOINT_SPEED_RAD_PER_SECOND,
            )
            default_duration = max(
                CONTROL_PERIOD_SECONDS,
                max(
                    abs(float(value) - default_value)
                    for value, default_value in zip(final_target, DEFAULT_ARM_POSE_RAD)
                ) / DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
            )
            current = workspace.get("return_transition_seconds")
            if current is None:
                workspace["return_transition_seconds"] = max(minimum, default_duration)


def _validate_arm_workspace(workspace: dict) -> None:
    if not isinstance(workspace, dict) or workspace.get("schema_version") not in (1, 2):
        raise HTTPException(status_code=400, detail="Arm workspace version is unsupported.")
    schema_version = workspace["schema_version"]
    workspace_id = workspace.get("id")
    name = workspace.get("name")
    if not isinstance(workspace_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", workspace_id):
        raise HTTPException(status_code=400, detail="Arm workspace ID is invalid.")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise HTTPException(status_code=400, detail="Arm workspace name must contain 1 to 120 characters.")
    catalog_source = workspace.get("catalog_source")
    if catalog_source is not None and (
        not isinstance(catalog_source, dict)
        or not isinstance(catalog_source.get("id"), str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", catalog_source["id"])
        or not isinstance(catalog_source.get("label"), str)
        or not catalog_source["label"]
        or len(catalog_source["label"]) > 160
    ):
        raise HTTPException(status_code=400, detail="Arm workspace catalog identity is invalid.")
    keyframes = workspace.get("keyframes")
    if not isinstance(keyframes, list) or not 1 <= len(keyframes) <= 128:
        raise HTTPException(status_code=400, detail="Arm workspace must contain between one and 128 keyframes.")
    motion_type = workspace.get("motion_type")
    if motion_type is None:
        motion_type = "pose" if len(keyframes) == 1 else "gesture"
    if not isinstance(motion_type, str) or motion_type not in {"pose", "gesture"}:
        raise HTTPException(status_code=400, detail="Arm workspace type must be pose or gesture.")
    if motion_type == "pose" and len(keyframes) != 1:
        raise HTTPException(status_code=400, detail="A pose must contain exactly one target position.")
    if motion_type == "gesture" and len(keyframes) < 2:
        raise HTTPException(status_code=400, detail="A gesture must contain at least two target positions.")
    return_duration = workspace.get("return_transition_seconds")
    if return_duration is None:
        final_target = keyframes[-1].get("target_rad")
        try:
            final_target = validate_arm_target(final_target)
        except Exception as error:
            raise HTTPException(status_code=400, detail=f"Arm return target: {error}") from error
        return_duration = max(
            CONTROL_PERIOD_SECONDS,
            max(
                abs(value - default_value)
                for value, default_value in zip(final_target, DEFAULT_ARM_POSE_RAD)
            ) / DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        )
    if (
        isinstance(return_duration, bool)
        or not isinstance(return_duration, (int, float))
        or not math.isfinite(float(return_duration))
        or not 0 <= float(return_duration) <= 3600
    ):
        raise HTTPException(status_code=400, detail="Arm return transition duration is invalid.")
    transitions = workspace.get("transitions") if schema_version == 2 else None
    if schema_version == 2 and (
        not isinstance(transitions, list) or len(transitions) != len(keyframes)
    ):
        raise HTTPException(status_code=400, detail="Arm workspace requires one transition for every pose.")
    starting_pose = (0.35, 0.18, 0.0, 0.87, 0.0, 0.35, -0.18, 0.0, 0.87, 0.0)
    previous_target = starting_pose
    seen_ids = set()
    seen_transition_ids = set()
    for index, keyframe in enumerate(keyframes):
        if not isinstance(keyframe, dict):
            raise HTTPException(status_code=400, detail=f"Arm keyframe {index + 1} is invalid.")
        frame_id = keyframe.get("id")
        if not isinstance(frame_id, str) or not frame_id or frame_id in seen_ids:
            raise HTTPException(status_code=400, detail=f"Arm keyframe {index + 1} ID is invalid or duplicated.")
        seen_ids.add(frame_id)
        try:
            target = validate_arm_target_collision_free(keyframe.get("target_rad"))
        except Exception as error:
            raise HTTPException(status_code=400, detail=f"Arm keyframe {index + 1}: {error}") from error
        try:
            validate_arm_transition_collision_free(previous_target, target)
        except Exception as error:
            raise HTTPException(
                status_code=400,
                detail=f"Arm keyframe {index + 1} transition: {error}",
            ) from error
        hold = keyframe.get("hold_seconds")
        if schema_version == 1:
            transition = keyframe.get("transition_seconds")
        else:
            transition_frame = transitions[index]
            expected_from_id = keyframes[index - 1]["id"] if index > 0 else None
            if (
                not isinstance(transition_frame, dict)
                or not isinstance(transition_frame.get("id"), str)
                or not transition_frame["id"]
                or transition_frame["id"] in seen_transition_ids
                or transition_frame.get("from_keyframe_id") != expected_from_id
                or transition_frame.get("to_keyframe_id") != frame_id
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"Arm transition {index + 1} must uniquely connect the preceding pose to this pose.",
                )
            seen_transition_ids.add(transition_frame["id"])
            transition = transition_frame.get("duration_seconds")
        if (
            isinstance(transition, bool) or not isinstance(transition, (int, float))
            or not math.isfinite(float(transition)) or not 0 <= float(transition) <= 3600
        ):
            raise HTTPException(status_code=400, detail=f"Arm keyframe {index + 1} transition duration is invalid.")
        if (
            isinstance(hold, bool) or not isinstance(hold, (int, float))
            or not math.isfinite(float(hold)) or not 0 <= float(hold) <= 3600
        ):
            raise HTTPException(status_code=400, detail=f"Arm keyframe {index + 1} hold duration is invalid.")
        minimum = max(
            abs(target[joint_index] - previous_target[joint_index])
            for joint_index in range(len(ARM_JOINT_NAMES))
        ) / MAX_JOINT_SPEED_RAD_PER_SECOND
        if float(transition) + 1e-9 < minimum:
            raise HTTPException(
                status_code=400,
                detail=f"Arm transition {index + 1} is too short; minimum is {minimum:.2f} seconds.",
            )
        previous_target = target
    if motion_type == "gesture":
        try:
            validate_arm_transition_collision_free(previous_target, keyframes[0]["target_rad"])
        except Exception as error:
            raise HTTPException(
                status_code=400,
                detail=f"Arm gesture repeat transition: {error}",
            ) from error
    try:
        validate_arm_transition_collision_free(previous_target, DEFAULT_ARM_POSE_RAD)
    except Exception as error:
        raise HTTPException(status_code=400, detail=f"Arm return transition: {error}") from error
    return_minimum = max(
        CONTROL_PERIOD_SECONDS,
        max(
            abs(previous_target[joint_index] - default_value)
            for joint_index, default_value in enumerate(DEFAULT_ARM_POSE_RAD)
        ) / MAX_JOINT_SPEED_RAD_PER_SECOND,
    )
    if float(return_duration) + 1e-9 < return_minimum:
        raise HTTPException(
            status_code=400,
            detail=f"Arm return transition is too short; minimum is {return_minimum:.2f} seconds.",
        )
    if workspace.get("preview_sample_hz") not in (5, 10, 15, 20, 30, 60):
        raise HTTPException(status_code=400, detail="Arm preview sample density is unsupported.")
    ending = workspace.get("ending")
    if not isinstance(ending, dict) or ending.get("behavior") != "release_in_final":
        raise HTTPException(status_code=400, detail="Arm workspace ending behavior is invalid.")
    lifecycle = workspace.get("lifecycle")
    if not isinstance(lifecycle, dict) or lifecycle.get("test_status") not in ("untested", "passed", "failed"):
        raise HTTPException(status_code=400, detail="Arm workspace test lifecycle is invalid.")
    if not isinstance(lifecycle.get("approved"), bool):
        raise HTTPException(status_code=400, detail="Arm workspace approval status is invalid.")
    evidence = lifecycle.get("test_evidence")
    if lifecycle["test_status"] in ("passed", "failed") and not isinstance(evidence, dict):
        raise HTTPException(status_code=400, detail="Arm workspace test evidence is missing.")
    if lifecycle["test_status"] == "passed" and evidence.get("passed_threshold") is not True:
        raise HTTPException(status_code=400, detail="Passing arm test evidence must meet the measured threshold.")
    if lifecycle["test_status"] == "failed" and evidence.get("passed_threshold") is not False:
        raise HTTPException(status_code=400, detail="Failed arm test evidence must record a threshold failure.")
    if lifecycle["approved"] and lifecycle["test_status"] != "passed":
        raise HTTPException(status_code=400, detail="Arm workspace approval requires a passed physical test.")
    if lifecycle["approved"] and (
        not isinstance(lifecycle.get("teacher_review"), dict)
        or lifecycle["teacher_review"].get("observed") is not True
        or not isinstance(lifecycle["teacher_review"].get("reviewed_at"), str)
        or not lifecycle["teacher_review"]["reviewed_at"]
    ):
        raise HTTPException(status_code=400, detail="Arm workspace approval requires a recorded teacher observation.")
    published_command = lifecycle.get("published_command")
    if published_command is not None and (
        not isinstance(published_command, str)
        or not re.fullmatch(r"sm_[a-f0-9]{32}", published_command)
    ):
        raise HTTPException(status_code=400, detail="Published arm motion ID is invalid.")
    try:
        encoded = json.dumps(workspace, allow_nan=False, separators=(",", ":"))
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="Arm workspace must contain valid JSON values.") from error
    if len(encoded.encode("utf-8")) > 2_000_000:
        raise HTTPException(status_code=413, detail="Arm workspace exceeds the 2 MB storage limit.")


def _arm_workspace_motion_signature(workspace: dict) -> tuple:
    keyframes = workspace.get("keyframes", [])
    transitions = workspace.get("transitions")
    transition_durations = (
        [max(CONTROL_PERIOD_SECONDS, float(transition.get("duration_seconds"))) for transition in transitions]
        if isinstance(transitions, list)
        else [
            max(CONTROL_PERIOD_SECONDS, float(frame.get("transition_seconds")))
            for frame in keyframes
        ]
    )
    poses = tuple(
        (
            frame.get("id"),
            tuple(frame.get("target_rad", [])),
            frame.get("hold_seconds"),
        )
        for frame in keyframes
    )
    return (
        workspace.get("motion_type") or (
            "pose" if len(keyframes) == 1 else "gesture"
        ),
        poses,
        tuple(transition_durations),
        workspace.get("ending"),
        workspace.get("return_transition_seconds"),
        workspace.get("catalog_source"),
    )


def _store_arm_workspace(
    workspace: dict,
    username: str,
    *,
    allow_stage_restore: bool = False,
    test_result: bool = False,
) -> dict:
    _normalize_arm_workspace_ending(workspace)
    _normalize_arm_workspace_type(workspace)
    _validate_arm_workspace(workspace)
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conflicting_id = conn.execute(
            """
            SELECT 1 FROM legacy_arm_workspaces
            WHERE workspace_id = ? AND username != ?
            """,
            (workspace["id"], username),
        ).fetchone()
        if conflicting_id is not None:
            raise HTTPException(
                status_code=409,
                detail="Arm workspace IDs must be unique across teachers because published motions use the ID.",
            )
        row = conn.execute(
            "SELECT workspace_json FROM legacy_arm_workspaces WHERE username = ? AND workspace_id = ?",
            (username, workspace["id"]),
        ).fetchone()
        stored = json.loads(row["workspace_json"]) if row else None
        stage = workspace.get("lifecycle") if isinstance(workspace.get("lifecycle"), dict) else {}
        if allow_stage_restore:
            if stage.get("test_status") not in ("untested", "passed", "failed"):
                raise HTTPException(status_code=400, detail="Imported arm test status is invalid.")
            if stage.get("test_status") == "passed" and (
                not isinstance(stage.get("test_evidence"), dict)
                or stage["test_evidence"].get("passed_threshold") is not True
            ):
                raise HTTPException(status_code=400, detail="Imported passing status requires passing test evidence.")
            if stage.get("approved") and stage.get("test_status") != "passed":
                raise HTTPException(status_code=400, detail="Imported approval requires a passed physical test.")
        elif test_result:
            workspace["lifecycle"] = {
                "test_status": stage.get("test_status", "failed"),
                "test_evidence": stage.get("test_evidence"),
                "approved": False,
                "published_command": None,
            }
        elif stored is not None and (
            _arm_workspace_motion_signature(stored)
            == _arm_workspace_motion_signature(workspace)
        ):
            workspace["lifecycle"] = stored.get("lifecycle", {
                "test_status": "untested", "test_evidence": None, "approved": False, "published_command": None,
            })
        else:
            workspace["lifecycle"] = {
                "test_status": "untested",
                "test_evidence": None,
                "approved": False,
                "published_command": None,
            }
        trajectory_unchanged = stored is not None and (
            stored.get("keyframes") == workspace.get("keyframes")
            and stored.get("ending") == workspace.get("ending")
            and stored.get("catalog_source") == workspace.get("catalog_source")
        )
        old_published_id = (stored or {}).get("lifecycle", {}).get("published_command")
        if old_published_id and (not trajectory_unchanged or test_result):
            has_starter_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'starter_motions'"
            ).fetchone()
            if has_starter_table:
                conn.execute(
                    "DELETE FROM starter_motions WHERE motion_id = ? AND controller_version = 'legacy'",
                    (old_published_id,),
                )
        payload = json.dumps(workspace, allow_nan=False, separators=(",", ":"))
        conn.execute(
            """
            INSERT INTO legacy_arm_workspaces (workspace_id, username, name, workspace_json, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(username, workspace_id) DO UPDATE SET
                name = excluded.name,
                workspace_json = excluded.workspace_json,
                updated_at = CURRENT_TIMESTAMP
            """,
            (workspace["id"], username, workspace["name"].strip(), payload),
        )
        conn.commit()
        return workspace
    except sqlite3.IntegrityError as error:
        raise HTTPException(status_code=409, detail="An arm workspace with that name already exists.") from error
    finally:
        conn.close()


@app.get("/api/robot/arm-workspaces")
def list_legacy_arm_workspaces(user: dict = Depends(auth_required)):
    _require_teacher(user)
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT workspace_json FROM legacy_arm_workspaces WHERE username = ? ORDER BY name COLLATE NOCASE",
            (user["username"],),
        ).fetchall()
        return {"workspaces": [json.loads(row["workspace_json"]) for row in rows]}
    finally:
        conn.close()


@app.put("/api/robot/arm-workspaces/{workspace_id}")
def save_legacy_arm_workspace(workspace_id: str, workspace: dict, user: dict = Depends(auth_required)):
    _require_teacher(user)
    if workspace.get("id") != workspace_id:
        raise HTTPException(status_code=400, detail="Arm workspace path and payload IDs do not match.")
    return _store_arm_workspace(workspace, user["username"])


def _arm_workspace_export_hash(workspaces: list[dict]) -> str:
    payload = json.dumps(workspaces, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@app.post("/api/robot/arm-workspaces/export")
def export_legacy_arm_workspaces(
    request: ArmWorkspaceExportRequest,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    if len(set(request.workspace_ids)) != len(request.workspace_ids):
        raise HTTPException(status_code=400, detail="Arm workspace export IDs must be unique.")
    conn = get_db_connection()
    try:
        workspaces = []
        for workspace_id in request.workspace_ids:
            row = conn.execute(
                "SELECT workspace_json FROM legacy_arm_workspaces WHERE username = ? AND workspace_id = ?",
                (user["username"], workspace_id),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Arm workspace {workspace_id!r} was not found.")
            workspaces.append(json.loads(row["workspace_json"]))
        export_token = secrets.token_urlsafe(32)
        conn.execute(
            """
            INSERT INTO legacy_arm_workspace_exports (token_hash, username, payload_hash)
            VALUES (?, ?, ?)
            """,
            (
                hashlib.sha256(export_token.encode("utf-8")).hexdigest(),
                user["username"],
                _arm_workspace_export_hash(workspaces),
            ),
        )
        conn.commit()
        return {"export_token": export_token, "workspaces": workspaces}
    finally:
        conn.close()


@app.post("/api/robot/arm-workspaces/import")
def import_legacy_arm_workspaces(
    request: ArmWorkspaceImportRequest,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    trusted_export = False
    if request.export_token:
        token_hash = hashlib.sha256(request.export_token.encode("utf-8")).hexdigest()
        conn = get_db_connection()
        try:
            export = conn.execute(
                """
                SELECT payload_hash FROM legacy_arm_workspace_exports
                WHERE token_hash = ? AND username = ?
                """,
                (token_hash, user["username"]),
            ).fetchone()
        finally:
            conn.close()
        if export is None or export["payload_hash"] != _arm_workspace_export_hash(request.workspaces):
            raise HTTPException(status_code=409, detail="Arm workspace export signature is invalid or belongs to another teacher.")
        trusted_export = True

    imported = []
    motions = []
    for imported_workspace in request.workspaces:
        workspace = dict(imported_workspace)
        lifecycle = workspace.get("lifecycle", {})
        if not trusted_export and (
            not isinstance(lifecycle, dict)
            or lifecycle.get("test_status") != "untested"
            or lifecycle.get("approved") is not False
            or lifecycle.get("published_command") is not None
        ):
            workspace["unverified_import"] = {
                "prior_lifecycle": lifecycle if isinstance(lifecycle, dict) else None,
                "warning": "Imported test and approval state was not server-authenticated; retest before approval.",
            }
            workspace["lifecycle"] = {
                "test_status": "untested",
                "test_evidence": None,
                "approved": False,
                "published_command": None,
            }
            lifecycle = workspace["lifecycle"]
        lifecycle = workspace.get("lifecycle", {})
        published_id = lifecycle.get("published_command") if isinstance(lifecycle, dict) else None
        if published_id:
            conn = get_db_connection()
            published = conn.execute(
                "SELECT code, controller_version FROM starter_motions WHERE motion_id = ?",
                (published_id,),
            ).fetchone()
            conn.close()
            expected_code = f"robot.arm_motion({json.dumps(workspace.get('id'))})"
            if published and (
                published["controller_version"] != "legacy"
                or published["code"].strip() != expected_code
            ):
                raise HTTPException(status_code=409, detail="Imported publication ID belongs to another motion.")
            if not published:
                motion = create_shared_starter_motion(
                    f"{str(workspace.get('name', 'Arm motion'))[:65]} (Arm)",
                    expected_code,
                    "legacy",
                    user["username"],
                )
                workspace["lifecycle"]["published_command"] = motion["id"]
                motions.append(motion)
            else:
                motions.extend(
                    motion for motion in list_shared_starter_motions(published_only=True)
                    if motion["id"] == published_id
                )
        imported.append(_store_arm_workspace(
            workspace,
            user["username"],
            allow_stage_restore=trusted_export,
        ))
    return {"workspaces": imported, "motions": motions}


@app.post("/api/robot/arm-workspaces/{workspace_id}/approve")
def approve_legacy_arm_workspace(
    workspace_id: str,
    request: ArmMotionApprovalRequest,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    if request.teacher_observation_confirmed is not True:
        raise HTTPException(status_code=400, detail="A teacher must confirm direct observation of the complete physical motion.")
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT workspace_json FROM legacy_arm_workspaces WHERE username = ? AND workspace_id = ?",
            (user["username"], workspace_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Arm workspace was not found.")
        workspace = json.loads(row["workspace_json"])
        lifecycle = workspace.get("lifecycle", {})
        if (
            lifecycle.get("test_status") != "passed"
            or not isinstance(lifecycle.get("test_evidence"), dict)
            or lifecycle["test_evidence"].get("passed_threshold") is not True
        ):
            raise HTTPException(status_code=409, detail="A successful physical test is required before teacher approval.")
        evidence_id = lifecycle["test_evidence"].get("evidence_id")
        evidence = conn.execute(
            """
            SELECT 1 FROM legacy_arm_test_evidence
            WHERE evidence_id = ? AND workspace_id = ? AND username = ?
            """,
            (evidence_id, workspace_id, user["username"]),
        ).fetchone()
        if evidence is None:
            raise HTTPException(status_code=409, detail="Stored raw test evidence is required before teacher approval.")
        workspace["lifecycle"]["approved"] = True
        workspace["lifecycle"]["teacher_review"] = {
            "observed": True,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
            "reviewed_by": user["username"],
            "notes": request.observation_notes.strip(),
        }
    finally:
        conn.close()
    saved = _store_arm_workspace(workspace, user["username"], allow_stage_restore=True)
    if isinstance(evidence_id, str):
        conn = get_db_connection()
        try:
            row = conn.execute(
                """
                SELECT evidence_json FROM legacy_arm_test_evidence
                WHERE evidence_id = ? AND workspace_id = ? AND username = ?
                """,
                (evidence_id, workspace_id, user["username"]),
            ).fetchone()
            if row is not None:
                evidence = json.loads(row["evidence_json"])
                evidence["teacher_review"] = saved["lifecycle"]["teacher_review"]
                conn.execute(
                    "UPDATE legacy_arm_test_evidence SET evidence_json = ? WHERE evidence_id = ?",
                    (json.dumps(evidence, allow_nan=False, separators=(",", ":")), evidence_id),
                )
                conn.commit()
        finally:
            conn.close()
    return saved


@app.get("/api/robot/arm-workspaces/{workspace_id}/evidence")
def get_legacy_arm_workspace_evidence(
    workspace_id: str,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    conn = get_db_connection()
    try:
        workspace_row = conn.execute(
            """
            SELECT workspace_json FROM legacy_arm_workspaces
            WHERE workspace_id = ? AND username = ?
            """,
            (workspace_id, user["username"]),
        ).fetchone()
        if workspace_row is None:
            raise HTTPException(status_code=404, detail="Arm workspace was not found.")
        lifecycle = json.loads(workspace_row["workspace_json"]).get("lifecycle", {})
        evidence_id = (
            lifecycle.get("test_evidence", {}).get("evidence_id")
            if isinstance(lifecycle.get("test_evidence"), dict)
            else None
        )
        if not isinstance(evidence_id, str):
            raise HTTPException(status_code=404, detail="No current physical test evidence is available for this arm workspace.")
        row = conn.execute(
            """
            SELECT evidence_json FROM legacy_arm_test_evidence
            WHERE evidence_id = ? AND workspace_id = ? AND username = ?
            """,
            (evidence_id, workspace_id, user["username"]),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="No physical test evidence is available for this arm workspace.")
    return json.loads(row["evidence_json"])


def get_published_arm_workspace(workspace_id: str) -> dict:
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT username, workspace_json FROM legacy_arm_workspaces WHERE workspace_id = ?",
            (workspace_id,),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        raise HTTPException(status_code=409, detail="The published arm motion workspace no longer exists.")
    if len(rows) != 1:
        raise HTTPException(status_code=409, detail="The published arm motion workspace ID is ambiguous.")
    workspace_row = rows[0]
    workspace = json.loads(workspace_row["workspace_json"])
    lifecycle = workspace.get("lifecycle", {})
    if (
        lifecycle.get("approved") is not True
        or not lifecycle.get("published_command")
        or lifecycle.get("test_status") != "passed"
        or lifecycle.get("test_evidence", {}).get("passed_threshold") is not True
        or not isinstance(lifecycle.get("test_evidence", {}).get("evidence_id"), str)
    ):
        raise HTTPException(status_code=409, detail="This arm motion is not currently approved and published.")
    conn = get_db_connection()
    try:
        evidence = conn.execute(
            """
            SELECT 1 FROM legacy_arm_test_evidence
            WHERE evidence_id = ? AND workspace_id = ? AND username = ?
            """,
            (
                lifecycle["test_evidence"]["evidence_id"],
                workspace_id,
                workspace_row["username"],
            ),
        ).fetchone()
    finally:
        conn.close()
    if evidence is None:
        raise HTTPException(status_code=409, detail="The physical test evidence for this arm motion is unavailable.")
    _validate_arm_workspace(workspace)
    return workspace


@app.post("/api/robot/arm-workspaces/{workspace_id}/publish")
def publish_legacy_arm_workspace(workspace_id: str, user: dict = Depends(auth_required)):
    _require_teacher(user)
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT workspace_json FROM legacy_arm_workspaces WHERE username = ? AND workspace_id = ?",
            (user["username"], workspace_id),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=404, detail="Arm workspace was not found.")
    workspace = json.loads(row["workspace_json"])
    lifecycle = workspace.get("lifecycle", {})
    if (
        lifecycle.get("approved") is not True
        or lifecycle.get("test_status") != "passed"
        or lifecycle.get("test_evidence", {}).get("passed_threshold") is not True
    ):
        raise HTTPException(status_code=409, detail="A successful physical test and teacher approval are required before publishing.")
    code = f"robot.arm_motion({json.dumps(workspace_id)})"
    existing_id = lifecycle.get("published_command")
    if existing_id:
        existing_motion = next(
            (
                motion for motion in list_shared_starter_motions(published_only=True)
                if motion["id"] == existing_id
            ),
            None,
        )
        if existing_motion and existing_motion["controller_version"] == "legacy" and existing_motion["code"].strip() == code:
            return {"workspace": workspace, "motion": existing_motion}
        conn = get_db_connection()
        try:
            conn.execute(
                "DELETE FROM starter_motions WHERE motion_id = ? AND controller_version = 'legacy'",
                (existing_id,),
            )
            conn.commit()
        finally:
            conn.close()
        workspace["lifecycle"]["published_command"] = None
    motion = None
    for suffix in range(1, 1000):
        label = f"{workspace['name'][:65]} (Arm {suffix})"
        try:
            motion = create_shared_starter_motion(label, code, "legacy", user["username"])
            break
        except HTTPException as error:
            if error.status_code != 409:
                raise
    if motion is None:
        raise HTTPException(status_code=409, detail="Could not create a unique published arm motion.")
    workspace["lifecycle"]["published_command"] = motion["id"]
    try:
        saved = _store_arm_workspace(workspace, user["username"], allow_stage_restore=True)
    except Exception:
        conn = get_db_connection()
        try:
            conn.execute("DELETE FROM starter_motions WHERE motion_id = ?", (motion["id"],))
            conn.commit()
        finally:
            conn.close()
        raise
    published_motion = next(
        (
            item for item in list_shared_starter_motions(published_only=True)
            if item["id"] == motion["id"]
        ),
        motion,
    )
    return {"workspace": saved, "motion": published_motion}


@app.post("/api/robot/arm-target-test")
def run_legacy_arm_target_test(
    request: LegacyArmTargetTestRequest,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    with _MOTION_START_LOCK:
        ensure_sdk_motion_available()
        if (request.target_rad is None) == (request.targets_rad is None):
            raise HTTPException(status_code=400, detail="Provide either target_rad or targets_rad, but not both.")
        targets = request.targets_rad if request.targets_rad is not None else [request.target_rad]
        if request.transition_seconds is not None and len(request.transition_seconds) != len(targets):
            raise HTTPException(status_code=400, detail="Provide one transition duration for each arm target.")
        if request.hold_seconds_by_target is not None and len(request.hold_seconds_by_target) != len(targets):
            raise HTTPException(status_code=400, detail="Provide one hold duration for each arm target.")
        if request.workspace is None:
            previous_target = DEFAULT_ARM_POSE_RAD
            for index, target in enumerate(targets):
                try:
                    checked_target = validate_arm_target_collision_free(target)
                    validate_arm_transition_collision_free(previous_target, checked_target)
                except Exception as error:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Arm test target {index + 1}: {error}",
                    ) from error
                previous_target = checked_target
            try:
                validate_arm_transition_collision_free(previous_target, DEFAULT_ARM_POSE_RAD)
            except Exception as error:
                raise HTTPException(status_code=400, detail=f"Arm test return transition: {error}") from error
        if request.workspace is not None:
            _normalize_arm_workspace_ending(request.workspace)
            _validate_arm_workspace(request.workspace)
            trajectory = request.workspace
            expected_catalog_id = (
                trajectory.get("catalog_source", {}).get("id")
                if isinstance(trajectory.get("catalog_source"), dict)
                else None
            )
            expected_targets = [frame["target_rad"] for frame in trajectory["keyframes"]]
            expected_transitions = (
                [transition["duration_seconds"] for transition in trajectory["transitions"]]
                if trajectory.get("schema_version") == 2
                else [frame["transition_seconds"] for frame in trajectory["keyframes"]]
            )
            expected_holds = [frame["hold_seconds"] for frame in trajectory["keyframes"]]
            final_target = trajectory["keyframes"][-1]["target_rad"]
            if trajectory.get("motion_type") == "gesture":
                first_target = trajectory["keyframes"][0]["target_rad"]
                wrap_duration = max(
                    CONTROL_PERIOD_SECONDS,
                    max(
                        abs(float(value) - float(first_value))
                        for value, first_value in zip(final_target, first_target)
                    ) / DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
                )
                expected_targets.append(first_target)
                expected_transitions.append(wrap_duration)
                expected_holds.append(0)
            return_transition = trajectory.get("return_transition_seconds")
            if return_transition is None:
                return_transition = max(
                    CONTROL_PERIOD_SECONDS,
                    max(
                        abs(float(value) - default_value)
                        for value, default_value in zip(final_target, DEFAULT_ARM_POSE_RAD)
                    ) / DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
                )
            expected_targets.append(list(DEFAULT_ARM_POSE_RAD))
            expected_transitions.append(return_transition)
            expected_holds.append(0)
            if (
                trajectory["id"] != request.candidate_id
                or request.catalog_id != expected_catalog_id
                or targets != expected_targets
                or request.transition_seconds != expected_transitions
                or request.hold_seconds_by_target != expected_holds
                or trajectory["ending"]["behavior"] != "release_in_final"
            ):
                raise HTTPException(status_code=400, detail="The submitted arm test does not match the saved trajectory.")

        def capture_arm_test_readings():
            deadline = time.monotonic() + _ARM_TEST_LOW_STATE_WAIT_SECONDS
            low_state = robot_low_state()
            while low_state.get("status") != "available" and time.monotonic() < deadline:
                time.sleep(0.02)
                low_state = robot_low_state()
            if low_state.get("status") != "available":
                reason = low_state.get("reason")
                detail = (
                    f"Fresh G1 LowState telemetry is required for arm calibration evidence: {reason}"
                    if reason
                    else "Fresh G1 LowState telemetry is required for arm calibration evidence."
                )
                raise HTTPException(status_code=503, detail=detail)
            pose_status = get_robot_pose(Response(), user)
            if not pose_status["ready"] or not pose_status.get("preferred_frame"):
                raise HTTPException(
                    status_code=503,
                    detail="A fresh preferred ROS pose is required to produce arm calibration evidence.",
                )
            pose = next(
                (
                    sample for sample in pose_status["poses"]
                    if sample["ready"] and sample["frame_id"] == pose_status["preferred_frame"]
                ),
                None,
            )
            if pose is None:
                raise HTTPException(
                    status_code=503,
                    detail="The preferred ROS pose is unavailable during arm calibration capture.",
                )
            joint_names = [entry["joint_name"] for entry in low_state["motor_joint_mapping"]]
            joint_state = {
                "joint_names": joint_names,
                "positions_rad": [
                    float(low_state["motor_state"][entry["motor_index"]]["q"])
                    for entry in low_state["motor_joint_mapping"]
                ],
                "received_at": low_state["received_at"],
                "age_ms": low_state["age_ms"],
            }
            return {
                "pose": {
                    key: pose[key]
                    for key in ("frame_id", "base_frame", "x", "y", "z", "yaw_rad", "timestamp", "age_ms", "source")
                },
                "joint_state": joint_state,
                "low_state": low_state,
            }

        try:
            initial_calibration_readings = capture_arm_test_readings()
            result = test_legacy_arm_targets(
                targets,
                candidate_id=request.candidate_id,
                catalog_id=request.catalog_id,
                hold_seconds=request.hold_seconds,
                transition_seconds=request.transition_seconds,
                hold_seconds_by_target=request.hold_seconds_by_target,
                include_recording=True,
                confirm_robot_stationary=request.confirm_robot_stationary,
                confirm_arm_area_clear=request.confirm_arm_area_clear,
                pose_provider=capture_arm_test_readings,
            )
            if request.workspace is not None:
                recording = result.pop("recording")
                evidence_id = f"armtest_{uuid.uuid4().hex}"
                evidence = {
                    "schema_version": 1,
                    "evidence_id": evidence_id,
                    "workspace_id": request.workspace["id"],
                    "catalog_identity": request.workspace.get("catalog_source"),
                    "candidate_id": result.get("candidate_id"),
                    "catalog_id": result.get("catalog_id"),
                    "tested_at": result.get("tested_at"),
                    "requested_targets_rad": result.get("requested_targets_rad"),
                    "requested_transition_seconds": result.get("requested_transition_seconds"),
                    "requested_hold_seconds_by_target": result.get("requested_hold_seconds_by_target"),
                    "ending_behavior": result.get("ending_behavior"),
                    "threshold_rad": result.get("threshold_rad"),
                    "passed_threshold": result.get("passed_threshold") is True,
                    "gesture_cycle_tested": trajectory.get("motion_type") == "gesture",
                    "sample_count": result.get("sample_count"),
                    "p95_error_rad_by_joint": result.get("p95_error_rad_by_joint"),
                    "target_results": result.get("target_results"),
                    "telemetry_quality": result.get("telemetry_quality"),
                    "initial_calibration_readings": initial_calibration_readings,
                    "recording": recording,
                    "teacher_review": None,
                }
                evidence_json = json.dumps(
                    evidence,
                    allow_nan=False,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                if len(evidence_json.encode("utf-8")) > 8_000_000:
                    raise HTTPException(status_code=413, detail="Arm test evidence exceeds the 8 MB storage limit.")
                conn = get_db_connection()
                try:
                    conn.execute(
                        """
                        INSERT INTO legacy_arm_test_evidence
                            (evidence_id, workspace_id, username, evidence_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (evidence_id, request.workspace["id"], user["username"], evidence_json),
                    )
                    conn.commit()
                finally:
                    conn.close()
                report = {
                    "evidence_id": evidence_id,
                    "candidate_id": result.get("candidate_id"),
                    "catalog_id": result.get("catalog_id"),
                    "passed_threshold": result.get("passed_threshold") is True,
                    "gesture_cycle_tested": evidence["gesture_cycle_tested"],
                    "tested_at": result.get("tested_at"),
                    "sample_count": result.get("sample_count"),
                    "p95_error_rad_by_joint": result.get("p95_error_rad_by_joint"),
                    "threshold_rad": result.get("threshold_rad"),
                    "target_results": result.get("target_results"),
                    "telemetry_quality": result.get("telemetry_quality"),
                }
                request.workspace["lifecycle"] = {
                    "test_status": "passed" if report["passed_threshold"] else "failed",
                    "test_evidence": report,
                    "approved": False,
                    "published_command": None,
                }
                result["workspace"] = _store_arm_workspace(
                    request.workspace,
                    user["username"],
                    test_result=True,
                )
                result["evidence_id"] = evidence_id
            return result
        finally:
            stop_low_state_subscriber()


@app.get("/api/robot/joint-state")
def get_robot_joint_state(
    response: Response,
    include_low_state: bool = Query(default=False),
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    response.headers["Cache-Control"] = "no-store, no-cache, max-age=0"
    provider_url = os.getenv("G1_DISTANCE_PROVIDER_URL", "").strip()
    provider_token = os.getenv("G1_DISTANCE_PROVIDER_TOKEN", "").strip()
    parsed_provider = urlsplit(provider_url)
    if (
        not provider_url
        or not provider_token
        or parsed_provider.scheme not in {"http", "https"}
        or not parsed_provider.netloc
    ):
        raise HTTPException(status_code=503, detail="Authenticated ROS joint-state provider is not configured.")
    if (
        parsed_provider.scheme == "http"
        and parsed_provider.hostname not in {"127.0.0.1", "::1", "localhost"}
    ):
        raise HTTPException(status_code=503, detail="Remote ROS joint-state providers require HTTPS.")
    provider_path = parsed_provider.path.rstrip("/")
    for suffix in ("/distance/front", "/distance/rear"):
        if provider_path.endswith(suffix):
            provider_path = provider_path[:-len(suffix)]
            break
    else:
        raise HTTPException(status_code=503, detail="ROS joint-state provider URL has an unsupported path.")
    joint_state_url = urlunsplit(
        (
            parsed_provider.scheme,
            parsed_provider.netloc,
            f"{provider_path}/joint_state",
            "include_low_state=true" if include_low_state else "",
            "",
        )
    )
    try:
        provider_response = httpx.get(
            joint_state_url,
            headers={"Authorization": f"Bearer {provider_token}", "Accept": "application/json"},
            timeout=0.5,
            follow_redirects=False,
        )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail="ROS joint-state provider could not be reached.") from error
    try:
        payload = provider_response.json()
    except ValueError:
        payload = {}
    if provider_response.status_code != 200:
        detail = payload.get("error") if isinstance(payload, dict) else None
        raise HTTPException(
            status_code=503,
            detail=detail if isinstance(detail, str) else "Fresh ROS joint-state data is unavailable.",
        )
    if (
        not isinstance(payload, dict)
        or payload.get("joint_names") != list(G1_JOINT_NAMES)
        or not isinstance(payload.get("received_at"), str)
        or not payload["received_at"]
        or not isinstance(payload.get("positions_rad"), list)
        or len(payload["positions_rad"]) != len(G1_JOINT_NAMES)
        or any(
            isinstance(position, bool)
            or not isinstance(position, (int, float))
            or not math.isfinite(position)
            for position in payload["positions_rad"]
        )
        or isinstance(payload.get("age_ms"), bool)
        or not isinstance(payload.get("age_ms"), (int, float))
        or not math.isfinite(payload["age_ms"])
        or not 0 <= payload["age_ms"] <= 250
    ):
        raise HTTPException(status_code=502, detail="ROS joint-state provider returned invalid or stale data.")
    result = {
        "joint_names": payload["joint_names"],
        "positions_rad": payload["positions_rad"],
        "received_at": payload.get("received_at"),
        "age_ms": payload["age_ms"],
    }
    if include_low_state:
        low_state = payload.get("low_state")
        if not isinstance(low_state, dict):
            low_state_result = {
                "status": "unavailable",
                "reason": "ROS provider did not return LowState telemetry.",
            }
        elif low_state.get("status") != "available":
            reason = low_state.get("reason")
            low_state_result = {
                "status": "unavailable",
                "reason": (
                    reason[:500]
                    if isinstance(reason, str) and reason
                    else "ROS LowState telemetry is unavailable."
                ),
            }
        else:
            expected_mapping = [
                {"joint_name": name, "motor_index": index}
                for name, index in JOINT_MOTOR_INDICES
            ]
            motors = low_state.get("motor_state")
            try:
                sample = G1LowStateSample.model_validate(low_state)
            except ValidationError:
                sample = None
            valid_motor_indices = (
                isinstance(motors, list)
                and len(motors) == low_state.get("motor_count")
                and all(
                    isinstance(motor, dict) and type(motor.get("index")) is int
                    for motor in motors
                )
                and [motor["index"] for motor in motors] == list(range(len(motors)))
            )
            if (
                low_state.get("source") != "ros2:/uni_edu/low_state"
                or low_state.get("motor_joint_mapping") != expected_mapping
                or not valid_motor_indices
                or sample is None
            ):
                low_state_result = {
                    "status": "unavailable",
                    "reason": "ROS provider returned invalid LowState telemetry or motor mapping.",
                }
            else:
                low_state_result = {
                    "status": "available",
                    "source": "ros2:/uni_edu/low_state",
                    **sample.model_dump(mode="json"),
                    "motor_joint_mapping": expected_mapping,
                }
        result["low_state"] = low_state_result
    return result


@app.get("/api/robot/pose")
def get_robot_pose(response: Response, user: dict = Depends(auth_required)):
    _require_teacher(user)
    response.headers["Cache-Control"] = "no-store, no-cache, max-age=0"
    provider_url = os.getenv("G1_DISTANCE_PROVIDER_URL", "").strip()
    provider_token = os.getenv("G1_DISTANCE_PROVIDER_TOKEN", "").strip()
    parsed_provider = urlsplit(provider_url)
    if (
        not provider_url
        or not provider_token
        or parsed_provider.scheme not in {"http", "https"}
        or not parsed_provider.netloc
    ):
        raise HTTPException(status_code=503, detail="Authenticated ROS pose provider is not configured.")
    if (
        parsed_provider.scheme == "http"
        and parsed_provider.hostname not in {"127.0.0.1", "::1", "localhost"}
    ):
        raise HTTPException(status_code=503, detail="Remote ROS pose providers require HTTPS.")
    provider_path = parsed_provider.path.rstrip("/")
    for suffix in ("/distance/front", "/distance/rear"):
        if provider_path.endswith(suffix):
            provider_path = provider_path[:-len(suffix)]
            break
    else:
        raise HTTPException(status_code=503, detail="ROS pose provider URL has an unsupported path.")
    pose_url = urlunsplit(
        (parsed_provider.scheme, parsed_provider.netloc, f"{provider_path}/pose", "", "")
    )
    try:
        provider_response = httpx.get(
            pose_url,
            headers={"Authorization": f"Bearer {provider_token}", "Accept": "application/json"},
            timeout=0.5,
            follow_redirects=False,
        )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail="ROS pose provider could not be reached.") from error
    try:
        payload = provider_response.json()
    except ValueError:
        payload = {}
    if provider_response.status_code != 200:
        detail = payload.get("error") if isinstance(payload, dict) else None
        raise HTTPException(
            status_code=503,
            detail=detail if isinstance(detail, str) else "Fresh ROS pose data is unavailable.",
        )
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("ready"), bool)
        or not isinstance(payload.get("poses"), list)
        or not 1 <= len(payload["poses"]) <= 4
    ):
        raise HTTPException(status_code=502, detail="ROS pose provider returned an invalid response.")

    poses = []
    seen_frames = set()
    for index, pose in enumerate(payload["poses"]):
        if not isinstance(pose, dict) or not isinstance(pose.get("ready"), bool):
            raise HTTPException(status_code=502, detail=f"ROS pose provider sample {index + 1} is invalid.")
        frame_id = pose.get("frame_id")
        base_frame = pose.get("base_frame")
        if (
            not isinstance(frame_id, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_/]{0,127}", frame_id)
            or "//" in frame_id
            or frame_id in seen_frames
            or not isinstance(base_frame, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_/]{0,127}", base_frame)
            or "//" in base_frame
        ):
            raise HTTPException(status_code=502, detail=f"ROS pose provider sample {index + 1} has invalid frames.")
        seen_frames.add(frame_id)
        if not pose["ready"]:
            error = pose.get("error")
            if error is not None and (not isinstance(error, str) or len(error) > 512):
                raise HTTPException(status_code=502, detail=f"ROS pose provider sample {index + 1} has an invalid error.")
            poses.append({
                "ready": False,
                "frame_id": frame_id,
                "base_frame": base_frame,
                "error": error,
            })
            continue
        timestamp = pose.get("timestamp")
        if not isinstance(timestamp, str):
            raise HTTPException(status_code=502, detail=f"ROS pose provider sample {index + 1} has no timestamp.")
        try:
            parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError as error:
            raise HTTPException(
                status_code=502,
                detail=f"ROS pose provider sample {index + 1} has an invalid timestamp.",
            ) from error
        age_ms = pose.get("age_ms")
        values = (pose.get("x"), pose.get("y"), pose.get("z"), pose.get("yaw_rad"), age_ms)
        if (
            parsed_timestamp.tzinfo is None
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                for value in values
            )
            or not 0 <= age_ms <= 1000
            or pose.get("source") not in {"tf2", "odometry"}
        ):
            raise HTTPException(
                status_code=502,
                detail=f"ROS pose provider sample {index + 1} is invalid or stale.",
            )
        poses.append({
            "ready": True,
            "frame_id": frame_id,
            "base_frame": base_frame,
            "x": float(pose["x"]),
            "y": float(pose["y"]),
            "z": float(pose["z"]),
            "yaw_rad": float(pose["yaw_rad"]),
            "timestamp": parsed_timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
            "age_ms": age_ms,
            "source": pose["source"],
        })
    ready_frames = {pose["frame_id"] for pose in poses if pose["ready"]}
    preferred_frame = payload.get("preferred_frame")
    if (
        payload["ready"] != bool(ready_frames)
        or (
            preferred_frame is not None
            and (not isinstance(preferred_frame, str) or preferred_frame not in ready_frames)
        )
        or (ready_frames and preferred_frame is None)
    ):
        raise HTTPException(status_code=502, detail="ROS pose provider readiness metadata is inconsistent.")
    error = payload.get("error")
    if error is not None and (not isinstance(error, str) or len(error) > 512):
        raise HTTPException(status_code=502, detail="ROS pose provider returned an invalid status message.")
    return {
        "ready": payload["ready"],
        "preferred_frame": preferred_frame,
        "poses": poses,
        "error": error,
    }


@app.post("/api/duet/connect")
def duet_connect(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting.")
    try:
        sdk_status = robot_status()
        if sdk_status.get("running"):
            raise HTTPException(status_code=409, detail="Stop the active SDK robot program before connecting DUET.")
        current = duet_controller_status()
        if current.get("controlLease") and current.get("ready") and current.get("motionOwner") == "duet":
            return current
        if current.get("programActive"):
            raise HTTPException(status_code=409, detail="Stop the active DUET program before connecting.")
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="ROS navigation owns locomotion; stop it before connecting DUET.")
        scan = active_lidar_scan()
        if scan:
            raise HTTPException(
                status_code=409,
                detail=f"LiDAR scan {scan['job_id']} is capturing the room; stop it before connecting DUET.",
            )
        if current.get("motionOwner") == "unknown":
            service_state = duet_controller_service_state()
            if service_state == "active":
                return {
                    **current,
                    "status": "service_active_gateway_unavailable",
                    "operatorActionRequired": True,
                    "message": (
                        "The DUET controller service is already running, but its motion gateway "
                        "is unavailable and its controller startup state cannot be verified. "
                        "Do not send commands or attempt a mode transition based on this status. "
                        "Have an onsite operator verify the controller build, service logs, and "
                        "the robot's physical state before taking further action."
                    ),
                }
            raise HTTPException(
                status_code=409,
                detail=(
                    current.get("error")
                    or "DUET ownership is unknown; refusing to connect or change controller ownership."
                ),
            )
        if current.get("motionOwner") == "duet":
            if current.get("ready") is not True:
                raise HTTPException(
                    status_code=409,
                    detail="DUET owns the low-command channel, but its gateway is not ready; refusing a controller transition.",
                )
            return connect_duet_controller()
        if current.get("motionOwner") not in {"none", None}:
            raise HTTPException(
                status_code=409,
                detail="DUET controller ownership is not confirmed released; refusing to connect.",
            )

        service_state = duet_controller_service_state()
        service_started = False
        if service_state in {"inactive", "dead"}:
            start_duet_controller_service()
            service_started = True
        elif service_state != "active":
            raise HTTPException(
                status_code=409,
                detail=f"DUET controller service is {service_state or 'in an unknown state'}; inspect its journal.",
            )

        current = duet_controller_status()
        if current.get("motionOwner") in {"unknown", "none"}:
            return {
                **current,
                "status": "service_active_gateway_unavailable",
                "operatorActionRequired": True,
                "message": (
                    (
                        "The DUET controller service started in its no-command handoff state. "
                        "It did not publish low-level commands or change the FSM. Do not switch to "
                        "FixStand if the robot is already in Velocity. Leave it there and press Connect "
                        "again when the gateway is ready. A missing gateway does not establish the "
                        "robot's actual FSM or posture. Do not attempt a mode transition based only on "
                        "this status. A qualified onsite operator must verify the controller and robot "
                        "state and follow the model-specific procedure before deciding whether "
                        "FixStand then Velocity is appropriate."
                        if service_started
                        else "The DUET controller service is active, but its command gateway is unavailable "
                        "and its startup state cannot be verified. Do not attempt a mode transition based "
                        "on this status; have an onsite operator verify the controller build, logs, and "
                        "robot's physical state."
                    )
                ),
            }
        if current.get("ready") is not True:
            raise HTTPException(status_code=409, detail=current.get("error") or "DUET gateway is not ready.")
        return connect_duet_controller()
    except DuetProgramValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except DuetControllerError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/duet/disconnect")
def duet_disconnect(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting.")
    try:
        if active_navigation_operation() or active_lidar_scan():
            raise HTTPException(
                status_code=409,
                detail="A navigation route or scan owns locomotion; stop and confirm it before disconnecting DUET.",
            )
        return disconnect_duet_controller()
    except DuetControllerError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/duet/handoff-to-legacy")
def duet_handoff_to_legacy(
    request: DuetLegacyHandoffRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if request.operator_confirmed_passive is not True:
        raise HTTPException(
            status_code=409,
            detail=(
                "Before switching, an onsite operator must verify the G1 is stable and press L1+A "
                "to select DUET's damped Passive state (not zero torque). "
                "The backend cannot verify physical stability or Passive state."
            ),
        )
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting.")
    try:
        sdk_status = robot_status()
        if sdk_status.get("running"):
            raise HTTPException(status_code=409, detail="Stop the active legacy SDK program before switching controllers.")
        duet_status = duet_controller_status()
        if duet_status.get("programActive") is True or duet_status.get("motionActive") is True:
            raise HTTPException(
                status_code=409,
                detail=(
                    "DUET still reports an active program or motion. Stop it and have the onsite operator "
                    "verify the robot is stable and in Passive before retrying."
                ),
            )
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="Stop and confirm the active navigation operation before switching controllers.")
        scan = active_lidar_scan()
        if scan:
            raise HTTPException(
                status_code=409,
                detail=f"LiDAR scan {scan['job_id']} is active; stop it before switching controllers.",
            )
        try:
            handoff = stop_duet_controller_service()
        except DuetControllerError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {
            "status": "handoff_complete",
            **handoff,
            "operatorConfirmedPassive": True,
            "physicalPassiveVerified": False,
        }
    finally:
        _MOTION_START_LOCK.release()


@app.get("/api/duet/status")
def get_duet_status(response: Response, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    response.headers["Cache-Control"] = "no-store, max-age=0"
    status = duet_controller_status()
    unit_path = Path.home() / ".config" / "systemd" / "user" / DUET_CONTROLLER_UNIT
    if not unit_path.exists() and not unit_path.is_symlink():
        return {**status, "controllerServiceActive": False}
    try:
        service_state = duet_controller_service_state()
    except DuetControllerError as error:
        return {
            **status,
            "controllerServiceActive": None,
            "controllerServiceError": str(error),
        }
    return {
        **status,
        "controllerServiceActive": service_state not in {"inactive", "dead"},
    }


@app.post("/api/duet/run")
def run_duet_code(request: DuetProgramRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting.")
    try:
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="ROS navigation owns locomotion; stop it before running DUET.")
        scan = active_lidar_scan()
        if scan:
            raise HTTPException(
                status_code=409,
                detail=f"LiDAR scan {scan['job_id']} is capturing the room; stop it before running DUET.",
            )
        if robot_status().get("running"):
            raise HTTPException(status_code=409, detail="An SDK robot program is already running.")
        shared_code = expand_shared_motion_calls(request.code, "duet")
        expanded_code = expand_duet_motion_calls(shared_code, user["username"])
        return execute_duet_program(
            expanded_code,
            safe_mode=teacher_safe_mode_enabled(user["username"]),
            safe_mode_stop_margin_m=SAFE_MODE_STOP_MARGIN_METERS,
        )
    except DuetProgramValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except DuetControllerError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/duet/fsm-transition")
def run_duet_fsm_transition(
    request: DuetFsmTransitionRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot operation is active.")
    try:
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="Stop ROS navigation before changing the DUET FSM.")
        scan = active_lidar_scan()
        if scan:
            raise HTTPException(
                status_code=409,
                detail=f"LiDAR scan {scan['job_id']} is capturing the room; stop it before changing the DUET FSM.",
            )
        if robot_status().get("running"):
            raise HTTPException(status_code=409, detail="Stop the active SDK program before changing the DUET FSM.")
        status = duet_controller_status()
        if status.get("programActive") is True:
            raise HTTPException(status_code=409, detail="Stop the active DUET program before changing its FSM.")
        if status.get("currentFsmId") != request.expected_fsm_id:
            raise HTTPException(status_code=409, detail="The DUET FSM changed; refresh its status before trying again.")
        try:
            return request_duet_fsm_transition(
                request.target,
                request.expected_fsm_id,
                request.operator_confirmed_stable,
            )
        except DuetControllerError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    finally:
        _MOTION_START_LOCK.release()


@app.get("/api/duet/motions")
def get_duet_motions(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return {"motions": list_duet_motions_for_user(user["username"])}


@app.post("/api/duet/motions")
def create_duet_motion(request: DuetMotionSaveRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return {"motion": save_duet_motion_for_user(user["username"], request.name, request.code)}


@app.get("/api/duet/recordings")
def get_duet_arm_recordings(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    return {"recordings": list_duet_arm_recordings_for_user(user["username"])}


@app.get("/api/robot/recordings")
def get_robot_motion_recordings(user: dict = Depends(auth_required)):
    _require_teacher(user)
    return {"recordings": list_robot_motion_recordings_for_user(user["username"])}


@app.post("/api/robot/recordings")
def create_robot_motion_recording(
    request: RobotMotionRecordingSaveRequest,
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    recording = save_robot_motion_recording_for_user(
        user["username"],
        request.name,
        request.controller_version,
        request.command,
        request.joint_names,
        request.frames,
        request.captured_at,
        request.capture_type,
        request.low_state_metadata,
        request.command_events,
    )
    return {"recording": recording}


@app.delete("/api/robot/recordings/{recording_id}")
def delete_robot_motion_recording(recording_id: str, user: dict = Depends(auth_required)):
    _require_teacher(user)
    if not delete_duet_arm_recording_for_user(user["username"], recording_id):
        raise HTTPException(status_code=404, detail="Recorded motion not found.")
    return {"deleted": True}


@app.post("/api/duet/recordings")
def create_duet_arm_recording(
    request: DuetArmRecordingSaveRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    recording = save_duet_arm_recording_for_user(user["username"], request.name, request.frames)
    return {"recording": recording}


@app.delete("/api/duet/recordings/{recording_id}")
def delete_duet_arm_recording(recording_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not delete_duet_arm_recording_for_user(user["username"], recording_id):
        raise HTTPException(status_code=404, detail="Recorded motion not found.")
    return {"deleted": True}


@app.post("/api/duet/stop")
def stop_duet_code(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    try:
        return stop_duet_controller()
    except DuetControllerError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/duet/commissioning")
def get_duet_commissioning(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    try:
        return duet_commissioning_status()
    except DuetControllerError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/duet/commissioning/evidence")
def get_duet_commissioning_evidence(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    try:
        return duet_commissioning_evidence()
    except DuetControllerError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.post("/api/duet/commissioning/start")
def start_duet_commissioning_route(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting.")
    try:
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="Stop ROS navigation before starting DUET commissioning.")
        if active_lidar_scan():
            raise HTTPException(status_code=409, detail="Stop LiDAR scanning before starting DUET commissioning.")
        if robot_status().get("running"):
            raise HTTPException(status_code=409, detail="Stop the legacy SDK program before DUET commissioning.")
        return start_duet_commissioning(user["username"])
    except DuetProgramValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except DuetControllerError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/duet/commissioning/step")
def run_duet_commissioning_route(request: DuetCommissioningStepRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting.")
    try:
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="Stop ROS navigation before running a DUET test step.")
        if active_lidar_scan():
            raise HTTPException(status_code=409, detail="Stop LiDAR scanning before running a DUET test step.")
        if robot_status().get("running"):
            raise HTTPException(status_code=409, detail="Stop the legacy SDK program before running a DUET test step.")
        return run_duet_commissioning_step(request.step_index)
    except DuetProgramValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except DuetControllerError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/duet/commissioning/review")
def review_duet_commissioning_route(
    request: DuetCommissioningReviewRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    try:
        return review_duet_commissioning_step(
            request.step_index,
            request.passed,
            request.observed,
            user["username"],
            request.observed_result,
            notes=request.notes,
        )
    except DuetProgramValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except DuetControllerError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/duet/commissioning/abort")
def abort_duet_commissioning_route(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    try:
        return abort_duet_commissioning(user["username"])
    except DuetControllerError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def _require_teacher(user):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")


def _validate_navigation_home_target(snapshot: dict, pose: dict[str, float]) -> None:
    metadata = snapshot.get("map")
    data = snapshot.get("data")
    if not isinstance(metadata, dict) or not isinstance(data, list):
        raise HTTPException(status_code=503, detail="The active map occupancy snapshot is unavailable.")
    try:
        footprint = automatic_calibration_model()["footprint"]
    except ValueError as error:
        raise HTTPException(status_code=503, detail="The supported G1 footprint model is unavailable.") from error
    resolution = float(metadata["resolution_m"])
    origin = metadata["origin"]
    delta_x = pose["x"] - float(origin["x"])
    delta_y = pose["y"] - float(origin["y"])
    origin_yaw = float(origin.get("yaw_rad", 0.0))
    cosine = math.cos(origin_yaw)
    sine = math.sin(origin_yaw)
    map_x = cosine * delta_x + sine * delta_y
    map_y = -sine * delta_x + cosine * delta_y
    column = math.floor(map_x / resolution)
    row = math.floor(map_y / resolution)
    robot_yaw = pose["yaw_rad"] - origin_yaw
    yaw_cosine = abs(math.cos(robot_yaw))
    yaw_sine = abs(math.sin(robot_yaw))
    longitudinal_extent = max(footprint["front"], footprint["rear"])
    radius_x = math.ceil(
        (longitudinal_extent * yaw_cosine + footprint["half_width"] * yaw_sine)
        / resolution
    )
    radius_y = math.ceil(
        (longitudinal_extent * yaw_sine + footprint["half_width"] * yaw_cosine)
        / resolution
    )
    width = metadata["width"]
    height = metadata["height"]
    if (
        column - radius_x < 0
        or column + radius_x >= width
        or row - radius_y < 0
        or row + radius_y >= height
    ):
        raise HTTPException(status_code=409, detail="Aligned origin footprint is outside the active map.")
    for cell_row in range(row - radius_y, row + radius_y + 1):
        for cell_column in range(column - radius_x, column + radius_x + 1):
            occupancy = data[cell_row * width + cell_column]
            if occupancy < 0 or occupancy >= 65:
                raise HTTPException(
                    status_code=409,
                    detail="Aligned origin footprint is unknown or occupied in the active map.",
                )


def _sensor_diagnostics():
    return {
        "lidar": {
            "discovery": discover_sensors(),
            "distance": distance_sensor_status(),
            "calibration": calibration_status(),
        },
        "cameras": discover_camera_sources(),
    }


@app.get("/api/sensors/camera/frame")
def get_robot_camera_frame(
    response: Response,
    topic: str = Query(..., min_length=2, max_length=256),
    user: dict = Depends(auth_required),
):
    _require_teacher(user)
    response.headers["Cache-Control"] = "no-store, no-cache, max-age=0"
    try:
        configured_sources = parse_camera_source_specs(
            os.getenv("G1_CAMERA_TOPICS_JSON", "[]")
        )
    except ValueError as error:
        raise HTTPException(status_code=503, detail="Camera relay configuration is invalid.") from error
    if topic not in {source["topic"] for source in configured_sources}:
        raise HTTPException(status_code=404, detail="Camera topic is not configured for streaming.")
    now_monotonic = time.monotonic()
    request_key = (user["username"], topic)
    with _CAMERA_FRAME_REQUEST_LOCK:
        last_request = _CAMERA_FRAME_LAST_REQUEST.get(request_key)
        if last_request is not None and now_monotonic - last_request < CAMERA_FRAME_MIN_INTERVAL_SECONDS:
            raise HTTPException(status_code=429, detail="Camera frame request rate limit exceeded.")
        _CAMERA_FRAME_LAST_REQUEST[request_key] = now_monotonic
        if len(_CAMERA_FRAME_LAST_REQUEST) > 128:
            oldest_key = min(_CAMERA_FRAME_LAST_REQUEST, key=_CAMERA_FRAME_LAST_REQUEST.get)
            _CAMERA_FRAME_LAST_REQUEST.pop(oldest_key, None)
    provider_url = os.getenv("G1_DISTANCE_PROVIDER_URL", "").strip()
    provider_token = os.getenv("G1_DISTANCE_PROVIDER_TOKEN", "").strip()
    parsed_provider = urlsplit(provider_url)
    if not provider_url or not provider_token or parsed_provider.scheme not in {"http", "https"} or not parsed_provider.netloc:
        raise HTTPException(status_code=503, detail="Authenticated sensor provider is not configured.")
    if parsed_provider.scheme == "http" and parsed_provider.hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(status_code=503, detail="Remote camera relays require HTTPS.")
    provider_path = parsed_provider.path.rstrip("/")
    for suffix in ("/distance/front", "/distance/rear"):
        if provider_path.endswith(suffix):
            provider_path = provider_path[:-len(suffix)]
            break
    else:
        raise HTTPException(status_code=503, detail="Sensor provider URL has an unsupported path.")
    frame_url = urlunsplit(
        (
            parsed_provider.scheme,
            parsed_provider.netloc,
            f"{provider_path}/camera/frame",
            f"topic={quote(topic, safe='')}",
            "",
        )
    )
    try:
        provider_response = httpx.get(
            frame_url,
            headers={"Authorization": f"Bearer {provider_token}", "Accept": "application/json"},
            timeout=1.0,
            follow_redirects=False,
        )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail="Camera provider could not be reached.") from error
    try:
        payload = provider_response.json()
    except ValueError:
        payload = {}
    if provider_response.status_code != 200:
        detail = payload.get("error") if isinstance(payload, dict) else None
        raise HTTPException(
            status_code=503,
            detail=detail if isinstance(detail, str) else "Camera frame is unavailable.",
        )
    if not isinstance(payload, dict) or payload.get("topic") != topic:
        raise HTTPException(status_code=502, detail="Camera provider returned an invalid source frame.")
    encoding = payload.get("encoding")
    channel_count = {"rgb8": 3, "bgr8": 3, "rgba8": 4, "bgra8": 4, "mono8": 1}.get(encoding)
    width = payload.get("width")
    height = payload.get("height")
    step = payload.get("step")
    frame_id = payload.get("frame_id")
    frame_data = payload.get("data_base64")
    if (
        encoding not in {"rgb8", "bgr8", "rgba8", "bgra8", "mono8"}
        or isinstance(width, bool)
        or not isinstance(width, int)
        or not 1 <= width <= MAX_CAMERA_WIDTH
        or isinstance(height, bool)
        or not isinstance(height, int)
        or not 1 <= height <= MAX_CAMERA_HEIGHT
        or isinstance(step, bool)
        or not isinstance(step, int)
        or channel_count is None
        or step < width * channel_count
        or not isinstance(frame_id, str)
        or not isinstance(frame_data, str)
        or len(frame_data) > (MAX_CAMERA_FRAME_BYTES * 4 // 3) + 8
    ):
        raise HTTPException(status_code=502, detail="Camera provider returned invalid frame metadata.")
    expected_frame = next(source["frame_id"] for source in configured_sources if source["topic"] == topic)
    if frame_id != expected_frame:
        raise HTTPException(status_code=502, detail="Camera provider frame does not match the configured camera frame.")
    try:
        raw_data = base64.b64decode(frame_data, validate=True)
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=502, detail="Camera provider returned invalid frame data.") from error
    if step * height != len(raw_data) or len(raw_data) > MAX_CAMERA_FRAME_BYTES:
        raise HTTPException(status_code=502, detail="Camera provider frame exceeds its configured bounds.")
    receive_age_ms = payload.get("receive_age_ms")
    stamp_age_ms = payload.get("stamp_age_ms")
    if any(
        isinstance(age, bool)
        or not isinstance(age, (int, float))
        or not math.isfinite(float(age))
        for age in (receive_age_ms, stamp_age_ms)
    ):
        raise HTTPException(status_code=502, detail="Camera provider frame ages are invalid.")
    if (
        not 0 <= float(receive_age_ms) <= CAMERA_FRAME_MAX_AGE_MS
        or not -CAMERA_FRAME_MAX_FUTURE_MS <= float(stamp_age_ms) <= CAMERA_FRAME_MAX_AGE_MS
    ):
        raise HTTPException(status_code=503, detail="Camera provider frame is stale or future-dated.")
    try:
        frame_timestamp = datetime.fromisoformat(str(payload.get("timestamp", "")).replace("Z", "+00:00"))
    except ValueError as error:
        raise HTTPException(status_code=502, detail="Camera provider timestamp is invalid.") from error
    if frame_timestamp.tzinfo is None:
        raise HTTPException(status_code=502, detail="Camera provider timestamp must include a timezone.")
    actual_stamp_age_ms = (datetime.now(timezone.utc) - frame_timestamp.astimezone(timezone.utc)).total_seconds() * 1000
    if not -CAMERA_FRAME_MAX_FUTURE_MS <= actual_stamp_age_ms <= CAMERA_FRAME_MAX_AGE_MS:
        raise HTTPException(status_code=503, detail="Camera provider frame timestamp is stale or future-dated.")
    response.headers.update(
        {
            "X-Camera-Topic": topic,
            "X-Camera-Frame-Id": frame_id,
            "X-Camera-Encoding": encoding,
            "X-Camera-Width": str(width),
            "X-Camera-Height": str(height),
            "X-Camera-Step": str(step),
            "X-Camera-Timestamp": str(payload.get("timestamp", "")),
            "X-Camera-Receive-Age-Ms": str(payload.get("receive_age_ms", "")),
            "X-Camera-Stamp-Age-Ms": str(payload.get("stamp_age_ms", "")),
        }
    )
    return Response(content=raw_data, media_type="application/octet-stream", headers=response.headers)


@app.get("/api/sensors/status")
def get_sensor_status(response: Response, user: dict = Depends(auth_required)):
    _require_teacher(user)
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return _sensor_diagnostics()


@app.post("/api/sensors/discover")
def run_sensor_discovery(response: Response, user: dict = Depends(auth_required)):
    _require_teacher(user)
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return _sensor_diagnostics()


@app.post("/api/sensors/service")
def operate_sensor_service(request: SensorServiceRequest, user: dict = Depends(auth_required)):
    _require_teacher(user)
    service_names = {
        "lidar_driver": "uni-edu-lidar-driver.service",
        "lidar_provider": "uni-edu-lidar-provider.service",
    }
    operation = "restart" if request.operation == "repair" else request.operation
    command = ["systemctl"]
    if os.getenv("G1_LIDAR_ROS_RUNTIME", "host") == "host":
        command.append("--user")
    command.extend([operation, service_names[request.sensor_id]])
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired as error:
        logger.warning(
            "Sensor service operation timed out: user=%s sensor=%s operation=%s",
            user["username"],
            request.sensor_id,
            request.operation,
        )
        raise HTTPException(
            status_code=504,
            detail="The managed sensor service operation timed out.",
        ) from error
    except OSError as error:
        logger.error("Could not execute managed sensor service operation: %s", error)
        raise HTTPException(
            status_code=503,
            detail="The managed sensor service controller is unavailable.",
        ) from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        logger.warning(
            "Sensor service operation failed: user=%s sensor=%s operation=%s status=%s",
            user["username"],
            request.sensor_id,
            request.operation,
            result.returncode,
        )
        raise HTTPException(
            status_code=409,
            detail=detail or "The managed sensor service operation failed.",
        )
    logger.info(
        "Sensor service operation completed: user=%s sensor=%s operation=%s",
        user["username"],
        request.sensor_id,
        request.operation,
    )
    return {
        "status": "accepted",
        "sensor_id": request.sensor_id,
        "operation": request.operation,
        "service": service_names[request.sensor_id],
    }


@app.get("/api/navigation/status")
def get_navigation_status(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    status = navigation_bridge_status()
    if status.get("map"):
        known_map_versions = record_navigation_map_version(status["map"])
    else:
        known_map_versions = list_navigation_map_versions()
    active_operation = active_navigation_operation()
    if active_operation:
        try:
            operation_status = navigation_operation_status(active_operation["operation_id"])
            operation_state = operation_status["status"]
            if operation_state == "succeeded":
                operation_state = "completed"
            update_navigation_operation(active_operation["operation_id"], operation_state)
            active_operation = {**operation_status, "status": operation_state}
            if operation_state not in _NAVIGATION_ACTIVE_STATES:
                active_operation = None
        except NavigationBridgeError as error:
            active_operation = {
                **active_operation,
                "status": "uncertain",
                "error": str(error),
            }
    return {
        **status,
        "knownMapVersions": known_map_versions,
        "activeOperation": active_operation,
        "home": get_navigation_home(),
    }


@app.get("/api/navigation/map")
def get_navigation_map(user: dict = Depends(auth_required)):
    snapshot = navigation_map_snapshot()
    if not snapshot["ready"]:
        raise HTTPException(status_code=503, detail=snapshot["error"])
    return {**snapshot, "knownMapVersions": record_navigation_map_version(snapshot["map"])}


@app.get("/api/navigation/home")
def get_navigation_home_route(user: dict = Depends(auth_required)):
    return {"home": get_navigation_home()}


@app.post("/api/navigation/home")
def set_navigation_home(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if active_navigation_operation() or active_lidar_scan() or robot_status().get("running"):
        raise HTTPException(status_code=409, detail="Stop active robot motion before setting the shared origin.")
    status = navigation_bridge_status()
    if status.get("ready") is not True or status.get("motionReady") is not True:
        raise HTTPException(
            status_code=503,
            detail=status.get("error") or "Fresh localization, map, LiDAR, robot link, and e-stop health are required to set origin.",
        )
    map_metadata = status.get("map")
    localization = status.get("localization")
    if not isinstance(map_metadata, dict) or not isinstance(localization, dict) or localization.get("ready") is not True:
        raise HTTPException(status_code=503, detail="A fresh localized pose and live map are required to set origin.")
    if map_metadata.get("map_id") is None or map_metadata.get("frame_id") != localization.get("frame_id"):
        raise HTTPException(status_code=503, detail="The current map and localization frames do not match.")
    reference_snapshot = navigation_map_snapshot()
    if (
        reference_snapshot.get("ready") is not True
        or not isinstance(reference_snapshot.get("map"), dict)
        or reference_snapshot["map"].get("map_id") != map_metadata.get("map_id")
        or reference_snapshot["map"].get("version") != map_metadata.get("version")
        or reference_snapshot["map"].get("frame_id") != map_metadata.get("frame_id")
    ):
        raise HTTPException(status_code=503, detail="A fresh occupancy snapshot matching localization is required to save origin.")
    pose = localization.get("pose") or {}
    home = {
        "map_id": map_metadata["map_id"],
        "map_version": map_metadata["version"],
        "frame_id": map_metadata["frame_id"],
        "x": float(pose["x"]),
        "y": float(pose["y"]),
        "yaw_rad": float(pose["yaw_rad"]),
    }
    try:
        home["reference_map"] = _pack_navigation_home_reference(reference_snapshot)
    except (TypeError, ValueError, KeyError) as error:
        raise HTTPException(status_code=503, detail=f"Could not save a bounded origin map reference: {error}") from error
    saved = save_navigation_home(home, user["username"])
    return {"status": "saved", "home": saved}


@app.post("/api/navigation/home/return")
def return_to_navigation_home(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    home = get_navigation_home(include_reference=True)
    if not home:
        raise HTTPException(status_code=409, detail="Set the shared starting origin before returning to it.")
    snapshot = navigation_map_snapshot()
    if not snapshot.get("ready") or not snapshot.get("map"):
        raise HTTPException(status_code=503, detail=snapshot.get("error") or "The live Nav2 map is unavailable.")
    current_map = snapshot["map"]
    try:
        stored_reference_map = home.get("reference_map")
        reference_map = _unpack_navigation_home_reference(stored_reference_map)
        active_reference = _pack_navigation_home_reference(snapshot)
        exact_same_grid = (
            current_map.get("map_id") == home["map_id"]
            and current_map.get("frame_id") == home["frame_id"]
            and all(
                reference_map["map"][key] == active_reference["map"][key]
                for key in ("map_id", "frame_id", "resolution_m", "width", "height", "origin")
            )
            and stored_reference_map.get("occupancy_zlib_b64") == active_reference.get("occupancy_zlib_b64")
        )
        if exact_same_grid:
            origin_alignment = {
                "ready": True,
                "status": "same_reference_grid",
                "score": 1.0,
                "overlap_ratio": 1.0,
                "unique_margin": 1.0,
                "rotation_rad": 0.0,
                "translation_m": {"x": 0.0, "y": 0.0},
            }
            transformed_pose = {
                "x": home["x"],
                "y": home["y"],
                "yaw_rad": home["yaw_rad"],
            }
        else:
            origin_alignment = align_occupancy_maps(reference_map, snapshot)
            transformed_pose = transform_pose_between_maps(
                home,
                reference_map,
                snapshot,
                origin_alignment,
            )
    except (MapAlignmentError, TypeError, ValueError, KeyError) as error:
        raise HTTPException(
            status_code=409,
            detail=f"Saved origin could not be aligned confidently to the active map: {error}. Set the origin again.",
        ) from error
    _validate_navigation_home_target(snapshot, transformed_pose)
    request = NavigationStartRequest(
        map_id=current_map["map_id"],
        version=current_map["version"],
        frame_id=current_map["frame_id"],
        waypoints=[transformed_pose],
        planner_mode="live",
        operation_kind="return_home",
    )
    result = start_navigation(request, user)
    return {**result, "origin_alignment": origin_alignment}


@app.post("/api/lidar/scan")
def start_lidar_scan(
    request: LidarScanStartRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if request.confirm_rotation is not True:
        raise HTTPException(
            status_code=400,
            detail="Teacher confirmation is required before the robot begins an in-place 360-degree scan.",
        )
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting or running.")
    try:
        if active_navigation_operation():
            raise HTTPException(status_code=409, detail="Cannot scan while ROS navigation owns locomotion.")
        if active_lidar_scan():
            raise HTTPException(status_code=409, detail="A LiDAR room scan is already active.")
        mode = _select_navigation_controller_mode()
        job_id = str(uuid.uuid4())
        _reserve_navigation_motion(job_id, "scan", mode)
        save_lidar_scan(job_id, "scanning", user["username"], rotation_status="submitted")
        try:
            scan = navigation_start_scan(job_id)
        except NavigationBridgeError as error:
            try:
                _stop_navigation_motion(job_id, reason="scan_start_error")
            except HTTPException:
                pass
            save_lidar_scan(
                job_id,
                "scanning",
                user["username"],
                rotation_status="uncertain",
                error=str(error),
            )
            raise HTTPException(status_code=503, detail=str(error)) from error
        save_lidar_scan(
            job_id,
            scan["status"],
            user["username"],
            rotation_status=scan["rotation_status"],
            rotation_radians=scan["rotation_radians"],
            error=scan.get("error"),
        )
        scan["job_id"] = job_id
        return scan
    finally:
        _MOTION_START_LOCK.release()


@app.get("/api/lidar/scan/{job_id}")
def get_lidar_scan_status(job_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    stored = get_lidar_scan(job_id)
    if not stored:
        raise HTTPException(status_code=404, detail="LiDAR scan job not found.")
    if stored["status"] in {"scanning", "completed"} and not stored["map_snapshot"]:
        try:
            scan = navigation_scan_status(job_id)
        except NavigationBridgeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        if scan["status"] in {"failed", "canceled"}:
            save_lidar_scan(
                job_id,
                scan["status"],
                stored["username"],
                rotation_status=scan["rotation_status"],
                rotation_radians=scan["rotation_radians"],
                error=scan.get("error"),
            )
            pin = _navigation_motion_pin()
            if pin.get("operation_id") == job_id and pin.get("state") != "latched":
                _stop_navigation_motion(job_id, terminal=True, reason="scan_terminal")
        return scan
    return {
        "job_id": stored["job_id"],
        "status": stored["status"],
        "point_count": stored["pointcloud"]["point_count"] if stored["pointcloud"] else 0,
        "map_version": stored["map_snapshot"]["map"]["version"] if stored["map_snapshot"] else None,
        "updated_at": stored["updated_at"],
        "rotation_status": stored["rotation_status"],
        "rotation_radians": stored["rotation_radians"],
        "error": stored["error"],
        "preview_points": [],
    }


@app.post("/api/lidar/scan/{job_id}/complete")
def complete_lidar_scan(job_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    stored = get_lidar_scan(job_id)
    if not stored:
        raise HTTPException(status_code=404, detail="LiDAR scan job not found.")
    if stored["status"] not in {"scanning", "completed"}:
        raise HTTPException(status_code=409, detail="Only an active LiDAR scan can be completed.")
    try:
        current_scan = navigation_scan_status(job_id)
        if current_scan["status"] in {"failed", "canceled"}:
            save_lidar_scan(
                job_id,
                current_scan["status"],
                stored["username"],
                rotation_status=current_scan["rotation_status"],
                rotation_radians=current_scan["rotation_radians"],
                error=current_scan.get("error"),
            )
            raise HTTPException(
                status_code=409,
                detail=current_scan.get("error") or "The 360-degree scan did not complete successfully.",
            )
        if current_scan.get("rotation_status") == "uncertain":
            raise HTTPException(
                status_code=503,
                detail=current_scan.get("error") or "Nav2 could not confirm the scan rotation state.",
            )
        if current_scan.get("rotation_status") == "cancel_requested":
            raise HTTPException(
                status_code=409,
                detail=current_scan.get("error") or "Nav2 has not confirmed that scan rotation stopped.",
            )
        if current_scan.get("rotation_status") != "completed":
            raise HTTPException(
                status_code=409,
                detail="Wait for the supervised 360-degree rotation to complete before validating the map.",
            )
        scan = navigation_complete_scan(job_id)
        if scan["status"] != "completed":
            save_lidar_scan(
                job_id,
                "failed",
                stored["username"],
                rotation_status=scan.get("rotation_status"),
                rotation_radians=scan.get("rotation_radians"),
                error=scan.get("error"),
            )
            raise HTTPException(status_code=409, detail=scan.get("error") or "LiDAR scan did not complete.")
        map_snapshot = navigation_scan_map_snapshot(job_id)
        if not map_snapshot["ready"]:
            raise NavigationBridgeError(map_snapshot.get("error") or "SLAM occupancy map is not ready.")
        if (
            map_snapshot["map"]["map_id"] != scan.get("map_id")
            or map_snapshot["map"]["version"] != scan.get("map_version")
        ):
            raise NavigationBridgeError("SLAM map changed while finalizing the scan; reload and scan again.")
        pointcloud = navigation_scan_pointcloud(job_id)
        if (
            pointcloud["frame_id"] != map_snapshot["map"]["frame_id"]
            or scan.get("frame_id") != map_snapshot["map"]["frame_id"]
        ):
            raise NavigationBridgeError("3D point cloud frame does not match the SLAM occupancy map.")
        if pointcloud["point_count"] < 1_000:
            raise NavigationBridgeError("The completed room scan contains too few unique 3D points.")
    except HTTPException:
        raise
    except NavigationBridgeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    save_lidar_scan(
        job_id, "completed", stored["username"],
        map_snapshot=map_snapshot, pointcloud=pointcloud,
        rotation_status=current_scan.get("rotation_status"),
        rotation_radians=current_scan.get("rotation_radians"),
    )
    return {
        "job_id": job_id,
        "status": "completed",
        "point_count": pointcloud["point_count"],
        "rotation_status": current_scan["rotation_status"],
        "rotation_radians": current_scan["rotation_radians"],
        "map": map_snapshot["map"],
    }


@app.post("/api/lidar/scan/{job_id}/cancel")
def cancel_lidar_scan(job_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    stored = get_lidar_scan(job_id)
    if not stored or stored["status"] != "scanning":
        raise HTTPException(status_code=409, detail="There is no active LiDAR scan to cancel.")
    try:
        _stop_navigation_motion(job_id, reason="teacher_scan_cancel")
        scan = navigation_cancel_scan(job_id)
    except NavigationBridgeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    save_lidar_scan(
        job_id,
        scan["status"],
        stored["username"],
        rotation_status=scan["rotation_status"],
        rotation_radians=scan["rotation_radians"],
        error=scan.get("error"),
    )
    return scan


@app.post("/api/lidar/map/publish")
def publish_lidar_map(request: LidarMapPublishRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    scan = get_lidar_scan(request.job_id)
    if not scan or scan["status"] != "completed" or not scan["map_snapshot"] or not scan["pointcloud"]:
        raise HTTPException(status_code=409, detail="Publish requires a completed, validated 3D room scan.")
    save_shared_lidar_map(scan["map_snapshot"], scan["pointcloud"], user["username"])
    return {
        "status": "published",
        "map": scan["map_snapshot"]["map"],
        "point_count": scan["pointcloud"]["point_count"],
    }


@app.get("/api/lidar/map")
def get_shared_lidar_map_endpoint(user: dict = Depends(auth_required)):
    enabled = get_shared_lidar_overlay_enabled()
    shared_map = get_shared_lidar_map()
    if user["role"] != "teacher" and not enabled:
        return {"enabled": False, "map": None, "pointcloud": None}
    return {
        "enabled": enabled,
        **(shared_map or {"map": None, "pointcloud": None}),
    }


@app.get("/api/lidar/settings")
def get_lidar_settings(user: dict = Depends(auth_required)):
    return {"show_shared_overlay": get_shared_lidar_overlay_enabled()}


@app.put("/api/lidar/settings")
def update_lidar_settings(
    request: SharedLidarSettingsRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    conn.execute(
        "UPDATE lidar_settings SET show_shared_overlay = ? WHERE id = 1",
        (int(request.show_shared_overlay),),
    )
    conn.commit()
    conn.close()
    return {"show_shared_overlay": request.show_shared_overlay}


@app.get("/api/planner/settings")
def get_planner_settings(user: dict = Depends(auth_required)):
    conn = get_db_connection()
    row = conn.execute("SELECT active_mode FROM planner_settings WHERE id = 1").fetchone()
    conn.close()
    if not row or row["active_mode"] not in {"manual", "sensor_corrected", "autonomous"}:
        raise HTTPException(status_code=503, detail="Path planner mode setting is unavailable or invalid.")
    return {"active_mode": row["active_mode"]}


@app.put("/api/planner/settings")
def update_planner_settings(
    request: PlannerSettingsRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    conn.execute(
        "UPDATE planner_settings SET active_mode = ? WHERE id = 1",
        (request.active_mode,),
    )
    conn.commit()
    conn.close()
    return {"active_mode": request.active_mode}


@app.get("/api/classroom/simulation-visibility")
def get_simulation_visibility(
    response: Response,
    user: dict = Depends(auth_required),
):
    response.headers["Cache-Control"] = "no-store, max-age=0"
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT show_simulation FROM simulation_visibility_settings WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=503, detail="Simulation visibility setting is unavailable.")
    return {"show_simulation": bool(row["show_simulation"])}


@app.put("/api/classroom/simulation-visibility")
def update_simulation_visibility(
    request: SimulationVisibilitySettingsRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO simulation_visibility_settings (id, show_simulation)
            VALUES (1, ?)
            ON CONFLICT(id) DO UPDATE SET show_simulation = excluded.show_simulation
            """,
            (int(request.show_simulation),),
        )
        conn.commit()
    finally:
        conn.close()
    return {"show_simulation": request.show_simulation}


@app.get("/api/classroom/sidebar-settings")
def get_classroom_sidebar_settings(response: Response, user: dict = Depends(auth_required)):
    response.headers["Cache-Control"] = "no-store, max-age=0"
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT locked_panels FROM classroom_sidebar_settings WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {"locked_panels": [], "configured": False}
    try:
        locked_panels = json.loads(row["locked_panels"])
    except (TypeError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=503, detail="Classroom sidebar settings are invalid.") from error
    valid_panels = {"blocks", "ide", "planner", "prompt", "camera"}
    if not isinstance(locked_panels, list) or any(panel not in valid_panels for panel in locked_panels):
        raise HTTPException(status_code=503, detail="Classroom sidebar settings are invalid.")
    return {"locked_panels": locked_panels, "configured": True}


@app.put("/api/classroom/sidebar-settings")
def update_classroom_sidebar_settings(
    request: SidebarSettingsRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    locked_panels = list(dict.fromkeys(request.locked_panels))
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO classroom_sidebar_settings (id, locked_panels, updated_at)
            VALUES (1, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(id) DO UPDATE SET
                locked_panels = excluded.locked_panels,
                updated_at = CURRENT_TIMESTAMP
            """,
            (json.dumps(locked_panels),),
        )
        conn.commit()
    finally:
        conn.close()
    return {"locked_panels": locked_panels, "configured": True}


@app.get("/api/classroom/command-visibility")
def get_classroom_command_visibility(response: Response, user: dict = Depends(auth_required)):
    response.headers["Cache-Control"] = "no-store, max-age=0"
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT hidden_command_types FROM classroom_command_visibility_settings WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise HTTPException(status_code=503, detail="Classroom command visibility settings are unavailable.")
    try:
        hidden_command_types = json.loads(row["hidden_command_types"])
    except (TypeError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=503, detail="Classroom command visibility settings are invalid.") from error
    if (
        not isinstance(hidden_command_types, list)
        or any(
            not isinstance(command_type, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,159}", command_type)
            for command_type in hidden_command_types
        )
    ):
        raise HTTPException(status_code=503, detail="Classroom command visibility settings are invalid.")
    return {"hidden_command_types": list(dict.fromkeys(hidden_command_types)), "configured": True}


@app.put("/api/classroom/command-visibility")
def update_classroom_command_visibility(
    request: CommandVisibilitySettingsRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    hidden_command_types = list(dict.fromkeys(request.hidden_command_types))
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,159}", item) for item in hidden_command_types):
        raise HTTPException(status_code=422, detail="Command type identifiers are invalid.")
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO classroom_command_visibility_settings (id, hidden_command_types, updated_at)
            VALUES (1, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(id) DO UPDATE SET
                hidden_command_types = excluded.hidden_command_types,
                updated_at = CURRENT_TIMESTAMP
            """,
            (json.dumps(hidden_command_types),),
        )
        conn.commit()
    finally:
        conn.close()
    return {"hidden_command_types": hidden_command_types, "configured": True}


def teacher_safe_mode_enabled(username: str) -> bool:
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT enabled FROM teacher_safe_mode_settings WHERE username = ?",
            (username,),
        ).fetchone()
    finally:
        conn.close()
    return bool(row["enabled"]) if row is not None else False


@app.get("/api/classroom/safe-mode")
def get_teacher_safe_mode(
    response: Response,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return {
        "enabled": teacher_safe_mode_enabled(user["username"]),
        "stop_margin_m": SAFE_MODE_STOP_MARGIN_METERS,
        "coverage": "front_rear_footprint",
        "full_coverage_available": False,
    }


@app.put("/api/classroom/safe-mode")
def update_teacher_safe_mode(
    request: SafeModeSettingsRequest,
    user: dict = Depends(auth_required),
):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    try:
        conn.execute(
            """
            INSERT INTO teacher_safe_mode_settings (username, enabled, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(username) DO UPDATE SET
                enabled = excluded.enabled,
                updated_at = CURRENT_TIMESTAMP
            """,
            (user["username"], int(request.enabled)),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "enabled": request.enabled,
        "stop_margin_m": SAFE_MODE_STOP_MARGIN_METERS,
        "coverage": "front_rear_footprint",
        "full_coverage_available": False,
    }


@app.websocket("/api/lidar/live")
async def lidar_live_updates(websocket: WebSocket):
    protocol = next(
        (
            value.strip() for value in websocket.headers.get("sec-websocket-protocol", "").split(",")
            if value.strip().startswith("edu-auth.")
        ),
        None,
    )
    token = protocol[len("edu-auth."):] if protocol else None
    user = get_user_from_token(token)
    if not user:
        await websocket.close(code=1008, reason="Authenticated classroom session required.")
        return
    await websocket.accept(subprotocol=protocol)
    loop = asyncio.get_running_loop()
    try:
        while True:
            scan = await loop.run_in_executor(None, active_lidar_scan)
            scan_status = None
            if scan:
                try:
                    scan_status = await loop.run_in_executor(
                        None, navigation_scan_status, scan["job_id"]
                    )
                    if scan_status["status"] in {"failed", "canceled"}:
                        await loop.run_in_executor(
                            None,
                            save_lidar_scan, scan["job_id"], scan_status["status"], "teacher"
                        )
                except NavigationBridgeError as error:
                    scan_status = {
                        "job_id": scan["job_id"],
                        "status": "unavailable",
                        "error": str(error),
                    }
            bridge_status = await loop.run_in_executor(None, navigation_bridge_status)
            shared_map_version = await loop.run_in_executor(None, get_shared_lidar_map_version)
            await websocket.send_json({
                "type": "live_update",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "navigation": {
                    "ready": bridge_status["ready"],
                    "motion_ready": bridge_status.get("motionReady", False),
                    "estop": bridge_status.get("estop"),
                    "robot_health": bridge_status.get("robotHealth"),
                    "status": bridge_status["status"],
                    "map": bridge_status.get("map"),
                    "localization": bridge_status.get("localization"),
                    "pointcloud_ready": bridge_status.get("pointcloudReady"),
                    "pointcloud_age_ms": bridge_status.get("pointcloudAgeMs"),
                    "diagnostics": bridge_status.get("diagnostics"),
                    "live_avoidance_ready": bridge_status.get("liveAvoidanceReady", False),
                    "live_obstacles": bridge_status.get("liveObstacles"),
                    "error": bridge_status.get("error"),
                },
                "scan": scan_status,
                "shared_overlay_enabled": await loop.run_in_executor(
                    None, get_shared_lidar_overlay_enabled
                ),
                "shared_map_version": shared_map_version,
            })
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return


@app.post("/api/navigation/start")
def start_navigation(request: NavigationStartRequest, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not _MOTION_START_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot motion operation is starting or running.")
    try:
        if active_lidar_scan():
            raise HTTPException(status_code=409, detail="Complete or cancel the active LiDAR scan before navigation.")
        mode = _select_navigation_controller_mode()
        operation_id = str(uuid.uuid4())
        route = {
            "map_id": request.map_id,
            "version": request.version,
            "frame_id": request.frame_id,
            "waypoints": request.waypoints,
            "planner_mode": request.planner_mode,
            "controller_mode": mode,
        }
        if request.queue_item_id:
            route["queue_item_id"] = request.queue_item_id
        if request.operation_kind:
            route["operation_kind"] = request.operation_kind
        static_map_snapshot = None
        if request.planner_mode == "static":
            shared_map = get_shared_lidar_map()
            static_map_snapshot = shared_map.get("map") if shared_map else None
        dispatch_started = False

        def persist_starting_operation():
            nonlocal dispatch_started
            _reserve_navigation_motion(operation_id, "route", mode)
            save_navigation_operation(
                {"operation_id": operation_id, "status": "starting"},
                user["username"],
                route,
            )
            dispatch_started = True

        try:
            operation = navigation_start_route(
                request.map_id,
                request.version,
                request.frame_id,
                request.waypoints,
                operation_id,
                on_dispatch=persist_starting_operation,
                planner_mode=request.planner_mode,
                static_map_snapshot=static_map_snapshot,
                allow_map_version_update=request.operation_kind == "return_home",
            )
        except NavigationBridgeError as error:
            if dispatch_started:
                update_navigation_operation(operation_id, "uncertain")
                try:
                    navigation_cancel_route(operation_id)
                except NavigationBridgeError:
                    pass
                try:
                    _stop_navigation_motion(operation_id, reason="route_start_error")
                except HTTPException:
                    pass
            raise HTTPException(status_code=503, detail=str(error)) from error
        save_navigation_operation(
            {"operation_id": operation_id, "status": operation.get("status", "accepted")},
            user["username"],
            route,
        )
        operation_status = "completed" if operation["status"] == "succeeded" else operation["status"]
        update_navigation_operation(operation_id, operation_status)
        if operation_status in {"completed", "canceled", "failed", "rejected"}:
            _stop_navigation_motion(operation_id, terminal=True, reason="route_terminal")
        return {**operation, "status": operation_status}
    finally:
        _MOTION_START_LOCK.release()


@app.post("/api/navigation/plan")
def preview_navigation_route(request: NavigationStartRequest, user: dict = Depends(auth_required)):
    if active_navigation_operation() or active_lidar_scan():
        raise HTTPException(status_code=409, detail="A route preview is unavailable while navigation owns locomotion.")
    if robot_status().get("running") or duet_controller_status().get("programActive"):
        raise HTTPException(status_code=409, detail="Stop the active robot program before requesting a route preview.")
    try:
        static_map_snapshot = None
        if request.planner_mode == "static":
            shared_map = get_shared_lidar_map()
            static_map_snapshot = shared_map.get("map") if shared_map else None
        return navigation_plan_route(
            request.map_id,
            request.version,
            request.frame_id,
            request.waypoints,
            planner_mode=request.planner_mode,
            static_map_snapshot=static_map_snapshot,
        )
    except NavigationBridgeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


def _sdk_route_from_navigation_trace(path_trace: list[dict]) -> tuple[str, list[dict]]:
    if not isinstance(path_trace, list) or len(path_trace) < 2:
        raise ValueError("Nav2 did not provide enough executed localization samples to save an SDK route.")
    sampled = [path_trace[0]]
    for point in path_trace[1:]:
        previous = sampled[-1]
        if (
            math.hypot(point["x"] - previous["x"], point["y"] - previous["y"]) >= 0.2
            or abs(point["yaw_rad"] - previous["yaw_rad"]) >= 0.2
        ):
            sampled.append(point)
    if len(sampled) < 2:
        raise ValueError("The recorded Nav2 route contains no measurable movement to save.")
    if len(sampled) > 200:
        raise ValueError("The recorded Nav2 route is too detailed to safely convert to SDK commands.")

    commands = ["robot.stand()"]
    for index in range(1, len(sampled)):
        from_point = sampled[index - 1]
        to_point = sampled[index]
        dx = to_point["x"] - from_point["x"]
        dy = to_point["y"] - from_point["y"]
        distance = math.hypot(dx, dy)
        direction = math.atan2(dy, dx)
        turn_delta = (direction - from_point["yaw_rad"] + math.pi) % (2 * math.pi) - math.pi
        if abs(turn_delta) >= 0.08:
            side = "left" if turn_delta > 0 else "right"
            degrees = min(180.0, abs(math.degrees(turn_delta)))
            commands.append(f'robot.turn("{side}", {degrees:.2f})')
        remaining = distance / 0.4
        while remaining >= 0.1:
            duration = min(10.0, remaining)
            commands.append(f"robot.walktime({duration:.3f})")
            remaining -= duration
    commands.append("robot.stand()")
    if len(commands) > 400:
        raise ValueError("The recorded Nav2 route exceeds the 400-command SDK editor limit.")

    start = path_trace[0]
    cosine = math.cos(start["yaw_rad"])
    sine = math.sin(start["yaw_rad"])
    waypoints = []
    for index, point in enumerate(path_trace):
        if index > 0 and math.hypot(
            point["x"] - path_trace[index - 1]["x"],
            point["y"] - path_trace[index - 1]["y"],
        ) < 0.2:
            continue
        dx = point["x"] - start["x"]
        dy = point["y"] - start["y"]
        waypoints.append({
            "id": f"planner-recorded-{index}",
            "x": round(dx * cosine + dy * sine, 2),
            "y": round(-dx * sine + dy * cosine, 2),
        })
    if len(waypoints) < 2:
        raise ValueError("The executed Nav2 trace produced fewer than two editable planner waypoints.")
    return "\n".join(commands), waypoints


@app.get("/api/navigation/operation/{operation_id}")
def get_navigation_operation(operation_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    conn = get_db_connection()
    row = conn.execute(
        "SELECT operation_id, status, route, updated_at FROM navigation_operations WHERE operation_id = ?",
        (operation_id,),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Navigation operation not found.")
    try:
        operation = navigation_operation_status(operation_id)
    except NavigationBridgeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    status = operation["status"]
    if status == "succeeded":
        status = "completed"
    update_navigation_operation(operation_id, status)
    if status in {"completed", "canceled", "failed", "rejected"}:
        pin = _navigation_motion_pin()
        if pin.get("operation_id") == operation_id and pin.get("state") != "latched":
            _stop_navigation_motion(operation_id, terminal=True, reason="route_terminal")
    route = json.loads(row["route"])
    queue_item_id = route.get("queue_item_id")
    if queue_item_id and status in {"completed", "canceled", "failed", "rejected"}:
        queue_status = "completed" if status == "completed" else "paused" if status == "canceled" else "failed"
        set_queue_item_status(queue_item_id, queue_status)
    if (
        queue_item_id
        and status == "completed"
        and not operation.get("path_trace_truncated")
        and not operation.get("path_trace_error")
    ):
        queue_item = next((item for item in list_queue_items() if item["id"] == queue_item_id), None)
        if queue_item and not queue_item.get("result_project"):
            try:
                generated_code, waypoints = _sdk_route_from_navigation_trace(operation.get("path_trace") or [])
                planner_request = queue_item.get("planner_request") or {}
                snapshot = queue_item.get("project_snapshot") or {}
                project_label = (
                    snapshot.get("plannerLabel")
                    or planner_request.get("planner_label")
                    or snapshot.get("name")
                    or "Autonomous route"
                )
                operation["saved_project"] = save_unique_project_for_user(
                    queue_item["student"],
                    {
                        "name": project_label,
                        "sceneObjects": snapshot.get("sceneObjects", []),
                        "plannerWaypoints": waypoints,
                        "generatedCode": generated_code,
                        "duetCode": snapshot.get("duetCode", ""),
                        "plannerMode": "autonomous",
                        "plannerLabel": project_label,
                        "plannerVariants": {"corrected": generated_code, "final": generated_code},
                        "selectedPlannerVariant": "final",
                    },
                    queue_item_id=queue_item_id,
                )
            except (HTTPException, sqlite3.Error, TypeError, ValueError) as error:
                operation["saved_project_error"] = str(getattr(error, "detail", error))
    return {
        **operation,
        "status": status,
        "route": route,
        "updated_at": row["updated_at"],
    }


@app.post("/api/navigation/operation/{operation_id}/stop")
def stop_navigation(operation_id: str, user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    if not active_navigation_operation():
        raise HTTPException(status_code=409, detail="There is no active navigation operation.")
    try:
        _stop_navigation_motion(operation_id, reason="teacher_cancel")
        operation = navigation_cancel_route(operation_id)
    except NavigationBridgeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    operation_status = operation.get("status", "cancel_requested")
    if operation_status == "succeeded":
        operation_status = "completed"
    update_navigation_operation(operation_id, operation_status)
    return {**operation, "status": operation_status}


def _validate_navigation_bridge_authorization(authorization: str | None) -> None:
    expected = os.getenv("G1_NAV_BRIDGE_TOKEN", "").strip()
    supplied = authorization.removeprefix("Bearer ").strip() if isinstance(authorization, str) else ""
    if len(expected) < 24 or not supplied or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="A valid navigation bridge bearer token is required.")


def _navigation_motion_source_active(operation_id: str, operation_kind: str) -> bool:
    conn = get_db_connection()
    if operation_kind == "scan":
        row = conn.execute(
            "SELECT status FROM lidar_scans WHERE job_id = ?", (operation_id,)
        ).fetchone()
        active = bool(row and row["status"] == "scanning")
    else:
        row = conn.execute(
            "SELECT status FROM navigation_operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        active = bool(row and row["status"] in _NAVIGATION_ACTIVE_STATES)
    conn.close()
    return active


@app.post("/api/internal/navigation-motion/{operation_id}/velocity")
def navigation_motion_velocity(
    operation_id: str,
    request: NavigationVelocityRequest,
    authorization: Optional[str] = Header(default=None),
):
    _validate_navigation_bridge_authorization(authorization)
    _navigation_motion_gate()
    try:
        operation_id = str(uuid.UUID(operation_id))
    except (ValueError, TypeError, AttributeError) as error:
        raise HTTPException(status_code=400, detail="Navigation operation ID must be a UUID.") from error
    values = (request.vx, request.vy, request.vyaw)
    if any(isinstance(value, bool) or not math.isfinite(float(value)) for value in values):
        raise HTTPException(status_code=422, detail="Navigation velocity values must be finite numbers.")
    if abs(request.vx) > 0.20 or request.vy != 0.0 or abs(request.vyaw) > 0.30:
        raise HTTPException(
            status_code=422,
            detail="Navigation accepts only bounded forward/reverse and yaw velocities; lateral/vertical motion is disabled.",
        )
    with _NAVIGATION_COMMAND_LOCK:
        pin = _navigation_motion_pin()
        if (
            pin["operation_id"] != operation_id
            or pin["state"] != "active"
            or pin["operation_kind"] not in {"route", "scan"}
            or not _navigation_motion_source_active(operation_id, pin["operation_kind"])
        ):
            raise HTTPException(status_code=409, detail="No matching active navigation operation owns locomotion.")
        try:
            _verify_pinned_navigation_mode(pin["controller_mode"])
            if pin["controller_mode"] == "legacy":
                result = navigation_set_velocity(request.vx, request.vyaw)
            elif pin["controller_mode"] == "duet":
                result = duet_navigation_move(
                    request.vx,
                    request.vyaw,
                    hardware_acceptance_verified=True,
                )
            else:
                raise HTTPException(status_code=503, detail="Pinned navigation controller mode is invalid.")
            return {**result, "operation_id": operation_id, "controller_mode": pin["controller_mode"]}
        except Exception as error:
            try:
                _verify_navigation_stop_owner(pin["controller_mode"])
                _stop_navigation_controller(pin["controller_mode"])
                _set_navigation_motion_state(operation_id, "stopped", str(error))
            except Exception as stop_error:
                try:
                    _set_navigation_motion_state(
                        operation_id, "latched", f"{error}; stop failed: {stop_error}"
                    )
                except Exception:
                    pass
            raise HTTPException(
                status_code=503,
                detail=f"Navigation velocity failed; cancellation/stop is required: {error}",
            ) from error


@app.post("/api/internal/navigation-motion/{operation_id}/stop")
def navigation_motion_stop(
    operation_id: str,
    request: NavigationStopRequest,
    authorization: Optional[str] = Header(default=None),
):
    _validate_navigation_bridge_authorization(authorization)
    try:
        operation_id = str(uuid.UUID(operation_id))
    except (ValueError, TypeError, AttributeError) as error:
        raise HTTPException(status_code=400, detail="Navigation operation ID must be a UUID.") from error
    return _stop_navigation_motion(operation_id, terminal=request.terminal, reason=request.reason)

@app.post("/api/stop")
def stop_code(user: dict = Depends(auth_required)):
    if user["role"] != "teacher":
        raise HTTPException(status_code=403, detail="Teacher role required")
    ensure_sdk_motion_available()
    return stop_robot()

@app.get("/api/status")
def get_status():
    return robot_status()


def find_available_port(start_port: int = 5179, max_tries: int = 20) -> int:
    for port in range(start_port, start_port + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No available port found starting from {start_port}")


# 托管前端静态文件 (构建后的 React 产物放在 backend/static 目录下)
# 使用绝对路径，避免从项目根目录或其他目录启动时出现空白页
@app.get("/", include_in_schema=False)
@app.get("/arm-motion-planner", include_in_schema=False)
def arm_motion_planner_page():
    return FileResponse(
        os.path.join(STATIC_DIR, "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

if __name__ == "__main__":
    import uvicorn

    preferred_port = int(os.getenv("UNI_EDU_PORT", "5179"))
    port = preferred_port
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("0.0.0.0", preferred_port))
    except OSError:
        port = find_available_port(preferred_port)
        print(f"Port {preferred_port} is already in use. Falling back to port {port}.")

    # 监听 0.0.0.0 允许局域网访问
    uvicorn.run(app, host="0.0.0.0", port=port)