from __future__ import annotations

import ast
import json
import math
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException

try:
    from .g1_low_state import G1LowStateCache
    from .g1_arm_sdk import (
        ARM_JOINT_NAMES,
        ARM_MOTOR_INDICES,
        CONTROL_PERIOD_SECONDS,
        DEFAULT_ARM_POSE_RAD,
        DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        MAX_JOINT_SPEED_RAD_PER_SECOND,
        WAIST_YAW_MOTOR_INDEX,
        WAIST_YAW_JOINT_NAME,
        G1ArmSdkController,
        G1ArmSdkError,
        create_unitree_g1_arm_sdk,
        validate_arm_target,
        validate_waist_yaw_target,
    )
    from .lidar_distance import DistanceSensorError, distance_sensor_status, get_front_distance_sample, get_rear_distance_sample
    from .safe_mode import (
        SAFE_MODE_STOP_MARGIN_METERS,
        current_navigation_safety_snapshot,
        obstacle_within_margin,
        registered_arm_obstacle,
        registered_base_obstacle,
    )
    from .velocity_slew import configured_velocity_slew_limits, slew_velocity
except ImportError:
    from g1_low_state import G1LowStateCache
    from g1_arm_sdk import (
        ARM_JOINT_NAMES,
        ARM_MOTOR_INDICES,
        CONTROL_PERIOD_SECONDS,
        DEFAULT_ARM_POSE_RAD,
        DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        MAX_JOINT_SPEED_RAD_PER_SECOND,
        WAIST_YAW_MOTOR_INDEX,
        WAIST_YAW_JOINT_NAME,
        G1ArmSdkController,
        G1ArmSdkError,
        create_unitree_g1_arm_sdk,
        validate_arm_target,
        validate_waist_yaw_target,
    )
    from lidar_distance import DistanceSensorError, distance_sensor_status, get_front_distance_sample, get_rear_distance_sample
    from safe_mode import (
        SAFE_MODE_STOP_MARGIN_METERS,
        current_navigation_safety_snapshot,
        obstacle_within_margin,
        registered_arm_obstacle,
        registered_base_obstacle,
    )
    from velocity_slew import configured_velocity_slew_limits, slew_velocity

if __package__:
    from .motion_processing.trajectory import (
        DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
        DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
    )
else:
    from motion_processing.trajectory import (
        DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
        DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
    )

_client = None
_arm_client = None
_arm_sdk_controller: G1ArmSdkController | None = None
_audio_client = None
_low_state_subscriber = None
_low_state_subscriber_lock = threading.Lock()
_low_state_subscription_attempted = False
_low_state_cache = G1LowStateCache()
_connected_interface = None
_connection_log_path: Path | None = None
_log_lock = threading.Lock()
_run_lock = threading.Lock()
_stop_requested = threading.Event()
_legacy_arm_hold_lock = threading.Lock()
_legacy_arm_hold: tuple[str, float] | None = None
_MAX_EXPANDED_COMMANDS = 400
_ARM_ACTION_REQUEST_SPACING_SECONDS = 2.0
_LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS = 20.0
_APPROVED_ARM_MOTION_METHODS = {
    "arm_motion", "pose", "gesture", "gesture_for", "gesture_for_finish",
    "gesture_while_stop", "gesture_while_finish", "pose_while",
}
_GESTURE_REPEAT_METHODS = {
    "gesture_for", "gesture_for_finish", "gesture_while_stop", "gesture_while_finish",
}
_ARM_TEST_SETTLE_SECONDS = 1.0
_DURABLE_LOG_EVENTS = {
    "connection_attempt",
    "connection_failed",
    "connected",
    "program_started",
    "program_completed",
    "program_failed",
    "command_failed",
    "safe_mode_motion_stopped",
    "safe_mode_sensor_failed",
    "safety_stop_failed",
    "safety_stop_requested",
    "stop_requested",
    "stop_failed",
    "legacy_arm_sdk_target_test",
    "legacy_arm_sdk_target_test_failed",
    "legacy_arm_sdk_release_failed",
}
_CONTINUOUS_MOVE_DURATION = 864000.0
_STEP_METERS = 0.345
_FORWARD_METERS_PER_SECOND = 0.4
_ESTIMATED_STEP_SPEEDS_METERS_PER_SECOND = {
    # Timestamped odometry shows forward step commands traveling about 11%
    # farther than matched backward commands at 3 and 5 steps (pooled median
    # ratio 1.107 across two recordings). Shorten only step-based forward
    # commands; timed-walk velocity/duration behavior remains unchanged.
    "walk": 0.30,
    "backward": 0.29,
    "slowwalk": 0.12,
}
# Legacy odometry and IMU readings show gait-specific drift and turn-angle error.
_STEP_STARTUP_DISTANCE_LOSS_METERS = 0.05
_FAST_STEP_ESTIMATED_SPEED_METERS_PER_SECOND = 0.503
_FAST_STEP_STARTUP_DISTANCE_LOSS_METERS = 0.256
# Pooled 3- and 5-step odometry trials show right sidesteps about 6% shorter;
# lower the right effective speed estimate to extend its duration.
_ESTIMATED_SIDESTEP_SPEEDS_METERS_PER_SECOND = {"left": 0.19, "right": 0.12}
_FORWARD_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.01
_SLOWWALK_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.015
_FASTWALK_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.015
_BACKWARD_STEP_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.075
_BACKWARD_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.07
_RIGHT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.01
_TURN_COMMAND_RADIANS_PER_SECOND = 0.6
_TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND = 0.5
_TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND_BY_COMMAND = {
    ("left", 15): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 8.5 / 15,
    ("right", 15): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 9.3 / 15,
    ("left", 45): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 43.5 / 45,
    ("left", 90): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 91.9 / 90,
    ("right", 45): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 49.7 / 45,
    ("right", 90): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 91.6 / 90,
    ("left", 180): _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND * 193.8 / 180,
}
# Counter-motion estimated from the repeated right-90-degree odometry displacement.
_RIGHT_90_TURN_PIVOT_CORRECTION_VELOCITY = (0.025, -0.069)
_LEFT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND = 0.01
_HEADING_FEEDBACK_START_TIMEOUT_SECONDS = 0.5
_HEADING_FEEDBACK_POLL_INTERVAL_SECONDS = 0.05
_HEADING_HOLD_GAIN = 0.8
_HEADING_HOLD_MAX_YAW_RATE = 0.15
_HEADING_HOLD_DEADBAND_RADIANS = math.radians(1)
_TURN_HEADING_GAIN = 1.2
_TURN_HEADING_MIN_YAW_RATE = 0.08
_TURN_HEADING_DEADBAND_RADIANS = math.radians(2)
_TURN_HEADING_TIMEOUT_MARGIN_SECONDS = 1.5
LOCOMOTION_HEADING_CORRECTION_MODES = ("imu_assisted", "calibrated_open_loop")
DEFAULT_LOCOMOTION_HEADING_CORRECTION_MODE = "imu_assisted"
_SAFE_MODE_POLL_INTERVAL_SECONDS = 0.1
_NAVIGATION_VELOCITY_LEASE_SECONDS = 0.25
_NAVIGATION_MAX_LINEAR_VELOCITY = 0.20
_NAVIGATION_MAX_YAW_RATE = 0.30
_NAVIGATION_REFRESH_INTERVAL_SECONDS = 0.1
_RPC_CLIENT_API_TIMEOUT = 3104
_navigation_command_lock = threading.Lock()
_navigation_velocity = (0.0, 0.0, 0.0)
_navigation_velocity_updated_at: float | None = None
_POSTURE_TRANSITION_FSM_IDS = {
    "squat_to_stand": 706,
    "lie_to_stand": 702,
    "stand_to_squat": 706,
}
_LEGACY_MODE_INPUTS = {
    "zero_movement": (1 << 5) | (1 << 11),
    "damping": (1 << 5) | (1 << 9),
    "locked_standing": (1 << 5) | (1 << 12),
    "running": (1 << 4) | (1 << 8),
}
_WIRELESS_CONTROLLER_PULSE_FRAMES = 15
_WIRELESS_CONTROLLER_PUBLISH_PERIOD_SECONDS = 0.01
_ARM_ACTION_IDS = {
    "release arm": 99,
    "two-hand kiss": 11,
    "left kiss": 12,
    "right kiss": 13,
    "hands up": 15,
    "clap": 17,
    "high five": 18,
    "hug": 19,
    "reject": 22,
    "right hand up": 23,
    "x-ray": 24,
    "face wave": 25,
    "high wave": 26,
    "shake hand": 27,
}
_ARM_HOLD_ACTION_IDS = {
    action: _ARM_ACTION_IDS[action]
    for action in (
        "two-hand kiss",
        "left kiss",
        "right kiss",
        "hands up",
        "high five",
        "hug",
        "reject",
        "right hand up",
        "x-ray",
    )
}
_ARM_ACTIONS_THAT_MAY_HOLD = {
    "hands up",
    "high five",
    "hug",
    "reject",
    "right hand up",
    "shake hand",
    "x-ray",
}


@lru_cache(maxsize=1)
def _legacy_arm_action_run_times() -> dict[str, float]:
    recordings_path = Path(__file__).resolve().parent.parent / "g1-recorded-motions.json"
    with recordings_path.open(encoding="utf-8") as recordings_file:
        recordings = json.load(recordings_file)
    if not isinstance(recordings, dict) or not isinstance(recordings.get("recordings"), list):
        raise RuntimeError(f"Legacy arm-action recordings are invalid: {recordings_path}")

    durations: dict[str, float] = {}
    for recording in recordings["recordings"]:
        if not isinstance(recording, dict) or recording.get("controller_version") != "legacy":
            continue
        command = recording.get("command")
        if not isinstance(command, str):
            continue
        match = re.fullmatch(r"""robot\.arm_action\(["']([^"']+)["']\)""", command)
        if not match or match.group(1) not in _ARM_ACTIONS_THAT_MAY_HOLD:
            continue
        frames = recording.get("frames")
        if not isinstance(frames, list) or not frames or not isinstance(frames[-1], dict):
            continue
        duration = frames[-1].get("time_s")
        if (
            isinstance(duration, bool)
            or not isinstance(duration, (int, float))
            or not math.isfinite(float(duration))
            or duration <= 0
        ):
            continue
        durations[match.group(1)] = float(duration)

    missing_actions = _ARM_ACTIONS_THAT_MAY_HOLD - durations.keys()
    if missing_actions:
        raise RuntimeError(
            "Recorded runtimes are missing for held Legacy arm actions: "
            + ", ".join(sorted(missing_actions))
        )
    return durations


class CommandValidationError(ValueError):
    pass


def _log_event(event: str, **details: Any) -> None:
    if _connection_log_path is None:
        return
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **details,
    }
    with _log_lock:
        with _connection_log_path.open("a", encoding="utf-8") as log_file:
            log_file.write(json.dumps(record, separators=(",", ":")) + "\n")
            log_file.flush()
            if event in _DURABLE_LOG_EVENTS:
                os.fsync(log_file.fileno())


def _set_legacy_arm_hold(token: str, active_until: float) -> None:
    global _legacy_arm_hold
    with _legacy_arm_hold_lock:
        _legacy_arm_hold = (token, active_until)


def _clear_legacy_arm_hold(token: str | None = None) -> None:
    global _legacy_arm_hold
    with _legacy_arm_hold_lock:
        if token is None or (_legacy_arm_hold is not None and _legacy_arm_hold[0] == token):
            _legacy_arm_hold = None


def _require_legacy_arm_released() -> None:
    with _legacy_arm_hold_lock:
        hold = _legacy_arm_hold
    if hold is None:
        return
    if math.isinf(hold[1]):
        raise HTTPException(
            status_code=409,
            detail="The previous Legacy arm action has not confirmed release. Run robot.arm_action(\"release arm\") before target testing.",
        )
    remaining = hold[1] - time.monotonic()
    if remaining <= 0:
        raise HTTPException(
            status_code=409,
            detail="The previous Legacy arm action has not confirmed release. Run robot.arm_action(\"release arm\") before target testing.",
        )
    raise HTTPException(
        status_code=409,
        detail=f"A Legacy arm preset is still active for about {remaining:.1f} seconds. Release it before target testing.",
    )


def _start_connection_log(interface: str, domain: int) -> None:
    global _connection_log_path
    log_dir = Path(os.getenv("G1_DATA_DIR", "/home/unitree/harry_botter"))
    try:
        log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        log_path = log_dir / f"robot-session-{timestamp}-{uuid.uuid4().hex[:8]}.jsonl"
        descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as log_file:
            log_file.write("")
        _connection_log_path = log_path
    except OSError as error:
        raise HTTPException(
            status_code=500,
            detail=f"Could not create the robot session log under {log_dir}: {error}",
        ) from error
    _log_event("connection_attempt", interface=interface, domain=domain)


def _start_low_state_subscriber() -> None:
    global _low_state_subscriber, _low_state_subscription_attempted
    if _client is None:
        return
    with _low_state_subscriber_lock:
        if _low_state_subscriber is not None or _low_state_subscription_attempted:
            return
        _low_state_subscription_attempted = True
        try:
            from unitree_sdk2py.core.channel import ChannelSubscriber
            from unitree_sdk2py.idl.unitree_hg.msg.dds_ import LowState_

            subscriber = ChannelSubscriber("rt/lowstate", LowState_)
            result = subscriber.Init(_low_state_cache.update, 10)
            if result not in (None, 0):
                raise RuntimeError(f"Unitree LowState subscriber initialization failed with code {result}.")
            _low_state_subscriber = subscriber
        except Exception as error:
            _low_state_cache.mark_unavailable(f"Unitree rt/lowstate subscription is unavailable: {error}")
            _log_event("low_state_subscription_failed", error=str(error))


def stop_low_state_subscriber() -> None:
    global _low_state_subscriber, _low_state_subscription_attempted
    with _low_state_subscriber_lock:
        subscriber = _low_state_subscriber
        _low_state_subscriber = None
        _low_state_subscription_attempted = False
        if subscriber is not None:
            try:
                subscriber.Close()
            except Exception as error:
                _low_state_subscription_attempted = True
                _low_state_cache.mark_unavailable(
                    f"Unitree rt/lowstate subscription could not be stopped: {error}"
                )
                _log_event("low_state_subscription_close_failed", error=str(error))
                raise RuntimeError(f"Could not stop Unitree rt/lowstate subscription: {error}") from error
        _low_state_cache.mark_unavailable("Unitree rt/lowstate subscription is stopped.")


def robot_low_state() -> dict[str, Any]:
    mapping = _low_state_cache.joint_mapping()
    if _client is None:
        return {
            "status": "unavailable",
            "reason": "Connect the Legacy SDK before reading Unitree LowState.",
            "motor_joint_mapping": mapping,
        }
    _start_low_state_subscriber()
    return {
        **_low_state_cache.snapshot(),
        "motor_joint_mapping": mapping,
    }


def _read_fresh_imu_yaw() -> float | None:
    state = robot_low_state()
    imu_state = state.get("imu_state")
    rpy = imu_state.get("rpy") if isinstance(imu_state, dict) else None
    if (
        state.get("status") != "available"
        or not isinstance(rpy, list)
        or len(rpy) != 3
        or isinstance(rpy[2], bool)
        or not isinstance(rpy[2], (int, float))
        or not math.isfinite(float(rpy[2]))
    ):
        return None
    return float(rpy[2])


def _wait_for_fresh_imu_yaw() -> float | None:
    _start_low_state_subscriber()
    deadline = time.monotonic() + _HEADING_FEEDBACK_START_TIMEOUT_SECONDS
    while True:
        yaw = _read_fresh_imu_yaw()
        if yaw is not None:
            return yaw
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        if _stop_requested.wait(min(_HEADING_FEEDBACK_POLL_INTERVAL_SECONDS, remaining)):
            raise HTTPException(status_code=409, detail="Robot program stopped by teacher.")


def _validate_arm_test_stationary_state(state: dict[str, Any]) -> None:
    if state.get("status") != "available":
        raise G1ArmSdkError(state.get("reason", "Fresh G1 LowState is unavailable."))
    motors = state.get("motor_state")
    imu = state.get("imu_state")
    if not isinstance(motors, list) or len(motors) < 27 or not isinstance(imu, dict):
        raise G1ArmSdkError("Fresh G1 LowState motor and IMU measurements are required for an arm test.")
    moving_base_indices = tuple(range(13))
    for index in (*moving_base_indices, *ARM_MOTOR_INDICES):
        if abs(float(motors[index]["dq"])) > (0.1 if index < 13 else 0.2):
            raise G1ArmSdkError("Arm target testing requires the G1 to be standing still.")
    roll, pitch, _ = imu["rpy"]
    if abs(roll) > 0.25 or abs(pitch) > 0.25:
        raise G1ArmSdkError("Arm target testing requires the G1 to be upright and stationary.")
    if any(abs(value) > 0.15 for value in imu["gyroscope"]):
        raise G1ArmSdkError("Arm target testing requires fresh, stable G1 IMU measurements.")


def _percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    if not ordered:
        raise G1ArmSdkError("Arm test produced no settled-pose measurements.")
    position = (len(ordered) - 1) * 0.95
    lower = math.floor(position)
    upper = math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def test_legacy_arm_targets(
    targets: list[list[float]],
    *,
    candidate_id: str | None = None,
    hold_seconds: float = 1.5,
    transition_seconds: list[float] | None = None,
    hold_seconds_by_target: list[float] | None = None,
    waist_yaw_rad_by_target: list[float] | None = None,
    trajectory_profile: str = "smoothstep",
    max_velocity_rad_s: float = DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    max_acceleration_rad_s2: float = DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
    max_jerk_rad_s3: float = DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
    catalog_id: str | None = None,
    include_recording: bool = True,
    confirm_robot_stationary: bool = False,
    confirm_arm_area_clear: bool = False,
    pose_provider: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not confirm_robot_stationary or not confirm_arm_area_clear:
        raise HTTPException(
            status_code=400,
            detail="Confirm the robot is standing still and the arm movement area is clear before testing.",
        )
    if not isinstance(targets, list) or not 1 <= len(targets) <= 130:
        raise HTTPException(status_code=400, detail="An arm test must contain between one and 130 targets.")
    if candidate_id is not None and (
        not isinstance(candidate_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", candidate_id)
    ):
        raise HTTPException(status_code=400, detail="Arm test candidate ID is invalid.")
    if catalog_id is not None and (
        not isinstance(catalog_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", catalog_id)
    ):
        raise HTTPException(status_code=400, detail="Arm test catalog ID is invalid.")
    try:
        checked_targets = [validate_arm_target(target) for target in targets]
        checked_waist_targets = (
            [validate_waist_yaw_target(target) for target in waist_yaw_rad_by_target]
            if waist_yaw_rad_by_target is not None
            else [None] * len(checked_targets)
        )
    except G1ArmSdkError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if len(checked_waist_targets) != len(checked_targets):
        raise HTTPException(status_code=400, detail="Provide one waist yaw target for each arm target.")
    if (
        isinstance(hold_seconds, bool)
        or not isinstance(hold_seconds, (int, float))
        or not math.isfinite(float(hold_seconds))
        or not 0 <= float(hold_seconds) <= 3600
    ):
        raise HTTPException(status_code=400, detail="Arm test hold duration must be from 0 to 3600 seconds.")
    if hold_seconds_by_target is not None and (
        not isinstance(hold_seconds_by_target, list)
        or len(hold_seconds_by_target) != len(checked_targets)
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or not 0 <= float(value) <= 3600
            for value in hold_seconds_by_target
        )
    ):
        raise HTTPException(status_code=400, detail="Each arm target must have a valid hold duration from 0 to 3600 seconds.")
    if transition_seconds is not None and (
        not isinstance(transition_seconds, list)
        or len(transition_seconds) != len(checked_targets)
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) < 0
            for value in transition_seconds
        )
    ):
        raise HTTPException(status_code=400, detail="Each arm target must have a positive finite transition duration.")
    if not isinstance(trajectory_profile, str) or trajectory_profile not in {"smoothstep", "recorded_linear", "ruckig"}:
        raise HTTPException(status_code=400, detail="Arm trajectory profile is unsupported.")
    if trajectory_profile == "ruckig":
        for label, value, maximum in (
            ("Maximum joint speed", max_velocity_rad_s, MAX_JOINT_SPEED_RAD_PER_SECOND),
            ("Maximum acceleration", max_acceleration_rad_s2, 100.0),
            ("Maximum jerk", max_jerk_rad_s3, 1000.0),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or not 0 < float(value) <= maximum
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"{label} must be greater than zero and at most {maximum:g}.",
                )
    if _client is None:
        raise HTTPException(status_code=409, detail="Connect the Legacy G1 SDK before testing arm targets.")
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot operation is running.")

    global _arm_sdk_controller
    operation_error: Exception | None = None
    release_error: Exception | None = None
    result: dict[str, Any] | None = None
    _stop_requested.clear()
    try:
        _require_legacy_arm_released()
        initial_state = robot_low_state()
        _validate_arm_test_stationary_state(initial_state)
        if _arm_sdk_controller is None:
            _arm_sdk_controller = create_unitree_g1_arm_sdk(_low_state_cache.snapshot)
        controller = _arm_sdk_controller
        test_started = time.monotonic()
        tested_at = datetime.now(timezone.utc)
        frames: list[dict[str, Any]] = []
        calibration_readings: list[dict[str, Any]] = []
        total_sample_count = 0
        last_received_at = None
        low_state_ages: list[float] = []
        joint_names = [entry["joint_name"] for entry in initial_state["motor_joint_mapping"]]
        joint_offsets = {name: index for index, name in enumerate(joint_names)}
        target_results = []
        movement_durations = []
        planned_targets = list(checked_targets)
        planned_waist_targets = list(checked_waist_targets)
        planned_transitions = list(transition_seconds) if transition_seconds is not None else [None] * len(checked_targets)
        planned_holds = (
            list(hold_seconds_by_target)
            if hold_seconds_by_target is not None
            else [hold_seconds] * len(checked_targets)
        )
        for target_index, (checked_target, checked_waist_yaw, requested_transition, target_hold) in enumerate(
            zip(planned_targets, planned_waist_targets, planned_transitions, planned_holds)
        ):
            target_error_samples = {joint_name: [] for joint_name in ARM_JOINT_NAMES}
            if checked_waist_yaw is not None:
                target_error_samples[WAIST_YAW_JOINT_NAME] = []
            target_low_state_ages: list[float] = []
            target_sample_count = 0
            hold_started = time.monotonic()
            last_capture_time = 0.0

            def capture_recorded_sample(commanded_target: Sequence[float]) -> None:
                nonlocal last_received_at, target_sample_count, total_sample_count
                state = robot_low_state()
                if state.get("status") != "available":
                    raise G1ArmSdkError(
                        state.get("reason", "G1 LowState became unavailable during recorded arm playback.")
                    )
                received_at = state["received_at"]
                if received_at == last_received_at:
                    return
                last_received_at = received_at
                sample_age_ms = float(state["age_ms"])
                low_state_ages.append(sample_age_ms)
                target_low_state_ages.append(sample_age_ms)
                joint_positions = [
                    float(state["motor_state"][entry["motor_index"]]["q"])
                    for entry in state["motor_joint_mapping"]
                ]
                for joint_name, target_position in zip(ARM_JOINT_NAMES, commanded_target):
                    target_error_samples[joint_name].append(
                        abs(joint_positions[joint_offsets[joint_name]] - target_position)
                    )
                if checked_waist_yaw is not None:
                    target_error_samples[WAIST_YAW_JOINT_NAME].append(
                        abs(
                            float(state["motor_state"][WAIST_YAW_MOTOR_INDEX]["q"])
                            - checked_waist_yaw
                        )
                    )
                target_sample_count += 1
                total_sample_count += 1
                if include_recording:
                    low_state = {
                        "timestamp": received_at,
                        "age_ms": state["age_ms"],
                        "motor_count": state["motor_count"],
                        "motor_state": state["motor_state"],
                        "imu_state": state["imu_state"],
                    }
                    frame = {
                        "time": round(time.monotonic() - test_started, 3),
                        "joints": joint_positions,
                        "low_state": low_state,
                    }
                    frames.append(frame)

            def capture_settled_sample() -> None:
                nonlocal last_capture_time, last_received_at, target_sample_count, total_sample_count
                elapsed = time.monotonic() - hold_started
                if (
                    elapsed < _ARM_TEST_SETTLE_SECONDS
                    or elapsed > _ARM_TEST_SETTLE_SECONDS + 1.5
                    or target_sample_count >= 10
                    or elapsed - last_capture_time < 0.2
                ):
                    return
                state = robot_low_state()
                if state.get("status") != "available":
                    raise G1ArmSdkError(
                        state.get("reason", "G1 LowState became unavailable during arm test capture.")
                    )
                received_at = state["received_at"]
                if received_at == last_received_at:
                    return
                last_received_at = received_at
                sample_age_ms = float(state["age_ms"])
                low_state_ages.append(sample_age_ms)
                target_low_state_ages.append(sample_age_ms)
                joint_positions = [
                    float(state["motor_state"][entry["motor_index"]]["q"])
                    for entry in state["motor_joint_mapping"]
                ]
                for joint_name, target_position in zip(ARM_JOINT_NAMES, checked_target):
                    target_error_samples[joint_name].append(
                        abs(joint_positions[joint_offsets[joint_name]] - target_position)
                    )
                if checked_waist_yaw is not None:
                    target_error_samples[WAIST_YAW_JOINT_NAME].append(
                        abs(
                            float(state["motor_state"][WAIST_YAW_MOTOR_INDEX]["q"])
                            - checked_waist_yaw
                        )
                    )
                target_sample_count += 1
                total_sample_count += 1
                if include_recording:
                    low_state = {
                        "timestamp": received_at,
                        "age_ms": state["age_ms"],
                        "motor_count": state["motor_count"],
                        "motor_state": state["motor_state"],
                        "imu_state": state["imu_state"],
                    }
                    frame = {
                        "time": round(time.monotonic() - test_started, 3),
                        "joints": joint_positions,
                        "low_state": low_state,
                    }
                    frames.append(frame)
                last_capture_time = elapsed

            move_options = {}
            if trajectory_profile != "smoothstep":
                move_options["profile"] = trajectory_profile
            if trajectory_profile == "ruckig":
                move_options.update({
                    "max_velocity_rad_s": max_velocity_rad_s,
                    "max_acceleration_rad_s2": max_acceleration_rad_s2,
                    "max_jerk_rad_s3": max_jerk_rad_s3,
                })
            if trajectory_profile == "recorded_linear":
                move_options["on_tick"] = capture_recorded_sample
            if checked_waist_yaw is not None:
                move_options["waist_yaw_rad"] = checked_waist_yaw
            if requested_transition is None:
                movement_duration = controller.move_to(
                    checked_target,
                    _stop_requested.is_set,
                    **move_options,
                )
            else:
                movement_duration = controller.move_to(
                    checked_target,
                    _stop_requested.is_set,
                    duration_seconds=max(CONTROL_PERIOD_SECONDS, float(requested_transition)),
                    **move_options,
                )
            movement_durations.append(movement_duration)
            hold_options = (
                {"waist_yaw_rad": checked_waist_yaw}
                if checked_waist_yaw is not None
                else {}
            )
            if trajectory_profile == "recorded_linear":
                if float(target_hold) > 0:
                    controller.hold(
                        checked_target,
                        float(target_hold),
                        _stop_requested.is_set,
                        **hold_options,
                    )
            else:
                controller.hold(
                    checked_target,
                    _ARM_TEST_SETTLE_SECONDS + max(1.0, float(target_hold)),
                    _stop_requested.is_set,
                    on_tick=capture_settled_sample,
                    **hold_options,
                )
            if pose_provider is not None and trajectory_profile != "recorded_linear":
                calibration_readings.append({
                    "target_index": min(target_index, len(checked_targets) - 1),
                    "sampled_at": datetime.now(timezone.utc).isoformat(),
                    "readings": pose_provider(),
                })
            minimum_samples = 1 if trajectory_profile == "recorded_linear" else 5
            if target_sample_count < minimum_samples:
                raise G1ArmSdkError(
                    f"Target {target_index + 1} captured only {target_sample_count} distinct LowState samples; "
                    f"at least {minimum_samples} are required."
                )
            target_errors = {
                joint_name: _percentile_95(samples)
                for joint_name, samples in target_error_samples.items()
            }
            target_results.append({
                "target_index": min(target_index, len(checked_targets) - 1),
                "target_rad": list(checked_target),
                **(
                    {"waist_yaw_rad": checked_waist_yaw}
                    if checked_waist_yaw is not None
                    else {}
                ),
                "movement_duration_seconds": round(movement_duration, 3),
                "sample_count": target_sample_count,
                "p95_error_rad_by_joint": target_errors,
                "passed_threshold": all(error <= 0.10 for error in target_errors.values()),
                "telemetry_quality": {
                    "low_state_complete": (
                        total_sample_count >= 5
                        if trajectory_profile == "recorded_linear"
                        else target_sample_count >= 5
                    ),
                    "distinct_low_state_samples": target_sample_count,
                    "max_low_state_age_ms": max(target_low_state_ages) if target_low_state_ages else None,
                    "failed_low_state_polls": 0,
                    "pose_snapshot_captured": (
                        pose_provider is not None
                        and trajectory_profile != "recorded_linear"
                    ),
                },
            })

        if pose_provider is not None and trajectory_profile == "recorded_linear":
            calibration_readings.append({
                "target_index": len(checked_targets) - 1,
                "sampled_at": datetime.now(timezone.utc).isoformat(),
                "readings": pose_provider(),
            })

        errors_by_joint = {
            joint_name: max(
                target_result["p95_error_rad_by_joint"][joint_name]
                for target_result in target_results
            )
            for joint_name in ARM_JOINT_NAMES
        }
        if any(target is not None for target in checked_waist_targets):
            errors_by_joint[WAIST_YAW_JOINT_NAME] = max(
                target_result["p95_error_rad_by_joint"].get(WAIST_YAW_JOINT_NAME, 0.0)
                for target_result in target_results
            )
        passed_threshold = all(target_result["passed_threshold"] for target_result in target_results)
        candidate_label = candidate_id or "target sequence"
        timestamp = datetime.now(timezone.utc)
        recording = None
        if include_recording:
            recording = {
                "name": f"Legacy arm SDK test {candidate_label} {timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')}",
                "controller_version": "legacy",
                "capture_type": "position_calibration" if pose_provider is not None else "motion",
                "command": (
                    f"Legacy G1 Arm SDK candidate {candidate_label} test; not yet approved for IDE or Blocks."
                ),
                "joint_names": joint_names,
                "captured_at": timestamp.isoformat(),
                "candidate_id": candidate_id,
                "catalog_id": catalog_id,
                "tested_at": tested_at.isoformat(),
                "requested_targets_rad": [list(target) for target in checked_targets],
                "requested_waist_yaw_rad_by_target": checked_waist_targets,
                "requested_transition_seconds": transition_seconds,
                "requested_trajectory_profile": trajectory_profile,
                "requested_hold_seconds_by_target": planned_holds[:len(checked_targets)],
                "ending_behavior": "release_in_final",
                "frames": frames,
                "target_results": target_results,
                "calibration_readings": calibration_readings,
                "threshold_rad": 0.10,
                "passed_threshold": passed_threshold,
                "telemetry_quality": {
                    "low_state_complete": (
                        total_sample_count >= 5
                        if trajectory_profile == "recorded_linear"
                        else total_sample_count >= 5 * len(planned_targets)
                    ),
                    "distinct_low_state_samples": total_sample_count,
                    "max_low_state_age_ms": max(low_state_ages) if low_state_ages else None,
                    "failed_low_state_polls": 0,
                    "pose_snapshots_captured": len(calibration_readings),
                },
                "low_state_metadata": {
                    "source": "unitree_sdk2py:rt/lowstate",
                    "status": "recorded",
                    "sample_count": len(frames),
                    "failed_polls": 0,
                    "reason": None,
                    "motor_joint_mapping": initial_state["motor_joint_mapping"],
                },
            }
        result = {
            "status": "completed",
            "channel": "rt/arm_sdk",
            "candidate_id": candidate_id,
            "catalog_id": catalog_id,
            "tested_at": tested_at.isoformat(),
            "joint_names": list(ARM_JOINT_NAMES),
            "target_rad": list(checked_targets[0]) if len(checked_targets) == 1 else None,
            "targets_rad": [list(target) for target in checked_targets],
            "waist_yaw_rad_by_target": checked_waist_targets,
            "ending_behavior": "release_in_final",
            "movement_duration_seconds": round(sum(movement_durations), 3),
            "sample_count": total_sample_count,
            "target_results": target_results,
            "p95_error_rad_by_joint": errors_by_joint,
            "threshold_rad": 0.10,
            "passed_threshold": passed_threshold,
            "teacher_review_required": True,
            "calibration_capture": pose_provider is not None,
            "calibration_readings": calibration_readings,
            "telemetry_quality": {
                "low_state_complete": (
                    total_sample_count >= 5
                    if trajectory_profile == "recorded_linear"
                    else total_sample_count >= 5 * len(planned_targets)
                ),
                "distinct_low_state_samples": total_sample_count,
                "max_low_state_age_ms": max(low_state_ages) if low_state_ages else None,
                "failed_low_state_polls": 0,
                "pose_snapshots_captured": len(calibration_readings),
            },
        }
        if recording is not None:
            result["recording"] = recording
        _log_event(
            "legacy_arm_sdk_target_test",
            targets_rad=[list(target) for target in checked_targets],
            sample_count=len(frames),
            target_results=target_results,
            p95_error_rad_by_joint=errors_by_joint,
            passed_threshold=passed_threshold,
        )
    except Exception as error:
        operation_error = error
        _log_event(
            "legacy_arm_sdk_target_test_failed",
            candidate_id=candidate_id,
            targets_rad=[list(target) for target in checked_targets],
            error=str(error),
        )
    finally:
        if _arm_sdk_controller is not None:
            try:
                _arm_sdk_controller.release()
            except Exception as error:
                release_error = error
                _log_event("legacy_arm_sdk_release_failed", error=str(error))
        _stop_requested.clear()
        _run_lock.release()

    if release_error is not None:
        detail = f"Could not safely release Legacy arm SDK control: {release_error}"
        if operation_error is not None:
            detail = f"Arm target test failed: {operation_error}. {detail}"
        raise HTTPException(status_code=502, detail=detail) from release_error
    if operation_error is not None:
        if isinstance(operation_error, HTTPException):
            raise operation_error
        if isinstance(operation_error, G1ArmSdkError):
            raise HTTPException(status_code=409, detail=str(operation_error)) from operation_error
        raise operation_error
    if result is None:
        raise HTTPException(status_code=500, detail="Arm target test completed without a report.")
    return result


def test_legacy_arm_target(
    target: list[float],
    *,
    candidate_id: str | None = None,
    hold_seconds: float = 1.5,
    confirm_robot_stationary: bool = False,
    confirm_arm_area_clear: bool = False,
) -> dict[str, Any]:
    return test_legacy_arm_targets(
        [target],
        candidate_id=candidate_id,
        hold_seconds=hold_seconds,
        confirm_robot_stationary=confirm_robot_stationary,
        confirm_arm_area_clear=confirm_arm_area_clear,
    )


def execute_approved_arm_workspace(
    workspace: dict[str, Any],
    controller: G1ArmSdkController,
    stop_requested: Callable[[], bool] = lambda: False,
    *,
    speed_rad_s: float | None = DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    hold_seconds: float | None = None,
    run_for_seconds: float | None = None,
    finish_after_seconds: float | None = None,
    stop_when: threading.Event | None = None,
    finish_cycle_when: threading.Event | None = None,
    repeat_count: int | None = None,
    repeat_until_finished: bool = False,
    hold_until: threading.Event | None = None,
    return_to_default: bool = False,
) -> dict[str, Any]:
    movement_seconds = 0.0
    operation_error: Exception | None = None
    release_error: Exception | None = None
    motion_started_at = time.monotonic()
    timed_out = False

    if speed_rad_s is not None and (
        isinstance(speed_rad_s, bool)
        or not isinstance(speed_rad_s, (int, float))
        or not math.isfinite(float(speed_rad_s))
        or not 0 < float(speed_rad_s) <= MAX_JOINT_SPEED_RAD_PER_SECOND
    ):
        raise HTTPException(status_code=400, detail="Arm speed must be above 0 and no greater than 30 rad/s.")
    if hold_seconds is not None and (
        isinstance(hold_seconds, bool)
        or not isinstance(hold_seconds, (int, float))
        or not math.isfinite(float(hold_seconds))
        or not 0 <= float(hold_seconds) <= 3600
    ):
        raise HTTPException(status_code=400, detail="Pose hold duration must be from 0 to 3600 seconds.")
    if run_for_seconds is not None and (
        isinstance(run_for_seconds, bool)
        or not isinstance(run_for_seconds, (int, float))
        or not math.isfinite(float(run_for_seconds))
        or not 0 < float(run_for_seconds) <= 3600
    ):
        raise HTTPException(status_code=400, detail="Gesture run duration must be above 0 and no greater than 3600 seconds.")
    if finish_after_seconds is not None and (
        isinstance(finish_after_seconds, bool)
        or not isinstance(finish_after_seconds, (int, float))
        or not math.isfinite(float(finish_after_seconds))
        or not 0 < float(finish_after_seconds) <= 3600
    ):
        raise HTTPException(status_code=400, detail="Gesture finish duration must be above 0 and no greater than 3600 seconds.")
    if repeat_count is not None and (
        isinstance(repeat_count, bool)
        or not isinstance(repeat_count, int)
        or not 1 <= repeat_count <= 20
    ):
        raise HTTPException(status_code=400, detail="Gesture cycle count must be from 1 to 20.")

    def command_stopped() -> bool:
        return (
            stop_requested()
            or (stop_when is not None and stop_when.is_set())
            or (
                run_for_seconds is not None
                and time.monotonic() >= motion_started_at + run_for_seconds
            )
        )

    def finish_requested() -> bool:
        return (
            (
                finish_after_seconds is not None
                and time.monotonic() >= motion_started_at + finish_after_seconds
            )
            or (finish_cycle_when is not None and finish_cycle_when.is_set())
        )

    def timed_completion_requested() -> bool:
        return (
            (run_for_seconds is not None and time.monotonic() >= motion_started_at + run_for_seconds)
            or (
                finish_after_seconds is not None
                and time.monotonic() >= motion_started_at + finish_after_seconds
            )
            or (stop_when is not None and stop_when.is_set())
            or (finish_cycle_when is not None and finish_cycle_when.is_set())
        )

    def move_at_speed(
        target: tuple[float, ...],
        planned_duration: float | None = None,
        stop_callback: Callable[[], bool] | None = None,
        waist_yaw_rad: float | None = None,
    ) -> float:
        should_stop = stop_callback or command_stopped
        trajectory_profile = workspace.get("trajectory_profile", "smoothstep")
        peak_speed_multiplier = 1.5 if trajectory_profile == "smoothstep" else 1.0
        move_options = (
            {"profile": trajectory_profile}
            if trajectory_profile != "smoothstep"
            else {}
        )
        if trajectory_profile == "ruckig":
            parameters = workspace.get("naturalization", {}).get("parameters", {})
            configured_speed = float(parameters.get("max_velocity_rad_s", DEFAULT_JOINT_SPEED_RAD_PER_SECOND))
            configured_acceleration = float(
                parameters.get("max_acceleration_rad_s2", DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED)
            )
            configured_jerk = float(parameters.get("max_jerk_rad_s3", DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED))
            move_options.update({
                "max_velocity_rad_s": min(
                    configured_speed,
                    float(speed_rad_s) if speed_rad_s is not None else configured_speed,
                ),
                "max_acceleration_rad_s2": configured_acceleration,
                "max_jerk_rad_s3": configured_jerk,
            })
            return controller.move_to(
                target,
                should_stop,
                duration_seconds=max(CONTROL_PERIOD_SECONDS, float(planned_duration or 0.0)),
                **move_options,
                **({"waist_yaw_rad": waist_yaw_rad} if waist_yaw_rad is not None else {}),
            )
        if workspace.get("source_recording") and trajectory_profile == "recorded_linear":
            return controller.move_to(
                target,
                should_stop,
                duration_seconds=max(CONTROL_PERIOD_SECONDS, float(planned_duration or 0.0)),
                **move_options,
                **({"waist_yaw_rad": waist_yaw_rad} if waist_yaw_rad is not None else {}),
            )
        if speed_rad_s is None:
            return controller.move_to(
                target,
                should_stop,
                duration_seconds=max(CONTROL_PERIOD_SECONDS, float(planned_duration or 0.0)),
                **move_options,
                **({"waist_yaw_rad": waist_yaw_rad} if waist_yaw_rad is not None else {}),
            )
        if (
            waist_yaw_rad is None
            and not return_to_default
            and speed_rad_s == DEFAULT_JOINT_SPEED_RAD_PER_SECOND
        ):
            return controller.move_to(
                target,
                should_stop,
                duration_seconds=max(CONTROL_PERIOD_SECONDS, float(planned_duration or 0.0)),
                **move_options,
            )
        if waist_yaw_rad is not None:
            move_options["waist_yaw_rad"] = waist_yaw_rad
        current = controller.measured_arm_positions()
        delta = max(
            max(abs(end - start) for start, end in zip(current, target)),
            (
                abs(waist_yaw_rad - controller.measured_waist_yaw())
                if waist_yaw_rad is not None
                else 0.0
            ),
        )
        duration = max(
            CONTROL_PERIOD_SECONDS,
            delta * peak_speed_multiplier / float(speed_rad_s),
            (planned_duration or 0.0) * DEFAULT_JOINT_SPEED_RAD_PER_SECOND / float(speed_rad_s),
        )
        if duration > 3600:
            raise HTTPException(status_code=400, detail="Arm transition would exceed 3600 seconds at the selected speed.")
        return controller.move_to(
            target,
            should_stop,
            duration_seconds=duration,
            **move_options,
        )

    try:
        transitions = workspace.get("transitions")
        completed_cycles = 0
        while True:
            cycle_completed = True
            for index, keyframe in enumerate(workspace["keyframes"]):
                target = validate_arm_target(keyframe["target_rad"])
                waist_yaw_rad = validate_waist_yaw_target(keyframe.get("waist_yaw_rad"))
                transition_seconds = (
                    transitions[index]["duration_seconds"]
                    if isinstance(transitions, list)
                    else keyframe["transition_seconds"]
                )
                if command_stopped():
                    cycle_completed = False
                    break
                movement_seconds += move_at_speed(
                    target,
                    float(transition_seconds),
                    waist_yaw_rad=waist_yaw_rad,
                )
                if command_stopped():
                    cycle_completed = False
                    break
                target_hold_seconds = (
                    float(hold_seconds)
                    if hold_seconds is not None
                    else float(keyframe["hold_seconds"])
                )
                if hold_until is not None:
                    while not hold_until.is_set():
                        if command_stopped():
                            cycle_completed = False
                            break
                        hold_options = (
                            {"waist_yaw_rad": waist_yaw_rad}
                            if waist_yaw_rad is not None
                            else {}
                        )
                        controller.hold(
                            target,
                            min(0.05, target_hold_seconds or 0.05),
                            command_stopped,
                            **hold_options,
                        )
                elif target_hold_seconds > 0:
                    hold_options = (
                        {"waist_yaw_rad": waist_yaw_rad}
                        if waist_yaw_rad is not None
                        else {}
                    )
                    controller.hold(
                        target,
                        target_hold_seconds,
                        command_stopped,
                        **hold_options,
                    )
                if not cycle_completed:
                    break
            if cycle_completed:
                completed_cycles += 1
            should_repeat = repeat_until_finished or (
                repeat_count is not None and completed_cycles < repeat_count
            )
            if (
                not cycle_completed
                or not should_repeat
                or finish_requested()
            ):
                break
        if cycle_completed and not command_stopped():
            for sample in workspace.get("return_samples") or []:
                target = validate_arm_target(sample["target_rad"])
                waist_yaw_rad = validate_waist_yaw_target(sample.get("waist_yaw_rad"))
                movement_seconds += move_at_speed(
                    target,
                    float(sample["transition_seconds"]),
                    stop_requested,
                    waist_yaw_rad=waist_yaw_rad,
                )
                if command_stopped():
                    break
        timed_out = timed_completion_requested()
        if return_to_default and not stop_requested():
            default_target = validate_arm_target(DEFAULT_ARM_POSE_RAD)
            default_waist_yaw = (
                0.0
                if any(
                    frame.get("waist_yaw_rad") is not None
                    for frame in [*workspace["keyframes"], *(workspace.get("return_samples") or [])]
                )
                else None
            )
            movement_seconds += move_at_speed(
                default_target,
                workspace.get("return_transition_seconds"),
                stop_requested,
                waist_yaw_rad=default_waist_yaw,
            )
    except Exception as error:
        if (
            (
                (run_for_seconds is not None and time.monotonic() >= motion_started_at + run_for_seconds)
                or (stop_when is not None and stop_when.is_set())
            )
            and not stop_requested()
        ):
            timed_out = True
            if return_to_default:
                try:
                    return_start = controller.measured_arm_positions()
                    return_waist_yaw = (
                        0.0
                        if any(frame.get("waist_yaw_rad") is not None for frame in workspace["keyframes"])
                        else None
                    )
                    return_delta = max(
                        max(
                            abs(end - start)
                            for start, end in zip(return_start, DEFAULT_ARM_POSE_RAD)
                        ),
                        (
                            abs(return_waist_yaw - controller.measured_waist_yaw())
                            if return_waist_yaw is not None
                            else 0.0
                        ),
                    )
                    configured_return = workspace.get("return_transition_seconds")
                    return_speed_rad_s = float(
                        speed_rad_s or DEFAULT_JOINT_SPEED_RAD_PER_SECOND
                    )
                    return_options = (
                        {"waist_yaw_rad": return_waist_yaw}
                        if return_waist_yaw is not None
                        else {}
                    )
                    movement_seconds += controller.move_to(
                        DEFAULT_ARM_POSE_RAD,
                        stop_requested,
                        duration_seconds=max(
                            CONTROL_PERIOD_SECONDS,
                            return_delta / return_speed_rad_s,
                            (
                                float(configured_return)
                                if isinstance(configured_return, (int, float))
                                and not isinstance(configured_return, bool)
                                else 0.0
                            ) * DEFAULT_JOINT_SPEED_RAD_PER_SECOND / return_speed_rad_s,
                        ),
                        **return_options,
                    )
                except Exception as return_error:
                    operation_error = return_error
        elif not (stop_when is not None and stop_when.is_set() and not stop_requested()):
            operation_error = error
    finally:
        try:
            controller.release()
        except Exception as error:
            release_error = error

    if release_error is not None:
        detail = f"Could not safely release Legacy arm SDK control: {release_error}"
        if operation_error is not None:
            detail = f"Approved arm motion failed: {operation_error}. {detail}"
        raise HTTPException(status_code=502, detail=detail) from release_error
    if operation_error is not None:
        if isinstance(operation_error, HTTPException):
            raise operation_error
        if isinstance(operation_error, G1ArmSdkError):
            raise HTTPException(status_code=409, detail=str(operation_error)) from operation_error
        raise operation_error
    return {
        "status": "completed",
        "keyframe_count": len(workspace["keyframes"]),
        "cycle_count": completed_cycles,
        "movement_duration_seconds": round(movement_seconds, 3),
        "ending_behavior": "return_to_default" if return_to_default else workspace["ending"]["behavior"],
        "timed_completion": timed_out,
        "arm_control_released": True,
    }


def execute_teacher_arm_demo(workspace: dict[str, Any]) -> dict[str, Any]:
    global _arm_sdk_controller
    if _arm_sdk_controller is None:
        _arm_sdk_controller = create_unitree_g1_arm_sdk(_low_state_cache.snapshot)
    return execute_approved_arm_workspace(
        workspace,
        _arm_sdk_controller,
        _stop_requested.is_set,
        speed_rad_s=None,
        return_to_default=True,
    )


def _number(value: ast.AST, name: str, minimum: float, maximum: float) -> float:
    if not isinstance(value, ast.Constant) or isinstance(value.value, bool) or not isinstance(value.value, (int, float)):
        raise CommandValidationError(f"{name} must be a numeric literal.")
    number = float(value.value)
    if not math.isfinite(number):
        raise CommandValidationError(f"{name} must be finite.")
    return min(maximum, max(minimum, number))


def _strict_number(value: ast.AST, name: str, minimum: float, maximum: float) -> float:
    if not isinstance(value, ast.Constant) or isinstance(value.value, bool) or not isinstance(value.value, (int, float)):
        raise CommandValidationError(f"{name} must be a numeric literal.")
    number = float(value.value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise CommandValidationError(f"{name} must be between {minimum:g} and {maximum:g}.")
    return number


def _choice(value: ast.AST, name: str, choices: tuple[str, ...]) -> str:
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        raise CommandValidationError(f"{name} must be a quoted string.")
    result = value.value.lower()
    if result not in choices:
        raise CommandValidationError(f"{name} must be one of: {', '.join(choices)}.")
    return result


def _integer_literal(value: ast.AST, name: str) -> int:
    if isinstance(value, ast.Constant) and not isinstance(value.value, bool) and isinstance(value.value, int):
        return value.value
    if (
        isinstance(value, ast.UnaryOp)
        and isinstance(value.op, ast.USub)
        and isinstance(value.operand, ast.Constant)
        and not isinstance(value.operand.value, bool)
        and isinstance(value.operand.value, int)
    ):
        return -value.operand.value
    raise CommandValidationError(f"{name} must be an integer literal.")


def _integer(value: ast.AST, name: str, minimum: int, maximum: int) -> int:
    number = _integer_literal(value, name)
    return min(maximum, max(minimum, number))


def _integer_choice(value: ast.AST, name: str, choices: tuple[int, ...]) -> int:
    number = _integer_literal(value, name)
    if number not in choices:
        raise CommandValidationError(f"{name} must be one of: {', '.join(map(str, choices))}.")
    return number


def _text(value: ast.AST, name: str, maximum: int = 120) -> str:
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        raise CommandValidationError(f"{name} must be a quoted string.")
    text = value.value
    if not text.strip() or len(text) > maximum or any(ord(character) < 32 or ord(character) == 127 for character in text):
        raise CommandValidationError(f"{name} must contain 1 to {maximum} printable characters.")
    return text


def _validate_call(node: ast.AST) -> dict[str, Any]:
    if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
        raise CommandValidationError("Only robot commands and bounded for/range loops are allowed.")
    call = node.value
    if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name) or call.func.value.id != "robot":
        raise CommandValidationError("Only robot.<command>(...) calls are allowed.")
    if call.keywords:
        raise CommandValidationError("Keyword arguments are not supported.")
    method = call.func.attr
    args = call.args

    if method in {"stand", *_POSTURE_TRANSITION_FSM_IDS}:
        if args:
            raise CommandValidationError(f"robot.{method}() takes no arguments.")
        return {"method": method}
    if method in {"walk", "backward", "slowwalk", "fastwalk"}:
        if len(args) != 1:
            raise CommandValidationError(f"robot.{method}() expects a step count.")
        return {"method": method, "steps": _integer(args[0], "steps", 1, 20)}
    if method in {"walktime", "backwardtime", "slowwalktime", "fastwalktime"}:
        if len(args) != 1:
            raise CommandValidationError(f"robot.{method}() expects a duration in seconds.")
        return {"method": method, "seconds": _number(args[0], "seconds", 0.1, 10)}
    if method == "wait":
        if len(args) != 1:
            raise CommandValidationError("robot.wait() expects a whole number duration from 1 to 20 seconds.")
        return {"method": method, "seconds": _integer(args[0], "seconds", 1, 20)}
    if method == "turn_around_180":
        if args:
            raise CommandValidationError("robot.turn_around_180() takes no arguments.")
        return {"method": method, "direction": "left", "degrees": 180}
    if method == "turn":
        if len(args) not in {1, 2}:
            raise CommandValidationError('robot.turn() expects a direction and optional angle, e.g. robot.turn("left", 90).')
        result = {"method": method, "direction": _choice(args[0], "direction", ("left", "right"))}
        result["degrees"] = _number(args[1], "degrees", 5, 180) if len(args) == 2 else 90
        return result
    if method == "sidestep":
        if len(args) not in {1, 2}:
            raise CommandValidationError('robot.sidestep() expects a direction and optional step count, e.g. robot.sidestep("left", 2).')
        return {
            "method": method,
            "direction": _choice(args[0], "direction", ("left", "right")),
            "steps": _integer(args[1], "steps", 1, 20) if len(args) == 2 else 1,
        }
    if method in {"getfsm", "getactions", "getvolume"}:
        if args:
            raise CommandValidationError(f"robot.{method}() takes no arguments.")
        return {"method": method}
    if method == "say":
        if len(args) != 2:
            raise CommandValidationError('robot.say() expects text and a speaker ID (0 for Chinese or 1 for English).')
        return {
            "method": method,
            "text": _text(args[0], "text"),
            "speaker": _integer_choice(args[1], "speaker", (0, 1)),
        }
    if method == "setvolume":
        if len(args) != 1:
            raise CommandValidationError("robot.setvolume() expects a volume from 0 to 100.")
        return {"method": method, "volume": _integer(args[0], "volume", 0, 100)}
    if method == "led":
        if len(args) != 3:
            raise CommandValidationError("robot.led() expects red, green, and blue values from 0 to 255.")
        return {
            "method": method,
            "red": _integer(args[0], "red", 0, 255),
            "green": _integer(args[1], "green", 0, 255),
            "blue": _integer(args[2], "blue", 0, 255),
        }
    if method == "playstop":
        if len(args) != 1:
            raise CommandValidationError('robot.playstop() expects an audio app name, e.g. robot.playstop("example").')
        app_name = _text(args[0], "app name", maximum=32)
        if not re.fullmatch(r"[A-Za-z0-9 _-]+", app_name):
            raise CommandValidationError("Audio app name may contain only letters, numbers, spaces, underscores, or hyphens.")
        return {"method": method, "app_name": app_name}

    if method == "arm_action":
        if len(args) != 1:
            raise CommandValidationError("robot.arm_action() expects one preset name from the built-in G1 arm-action list.")
        action = _choice(args[0], "arm preset", tuple(_ARM_ACTION_IDS))
        return {"method": method, "action": action, "action_id": _ARM_ACTION_IDS[action]}
    if method == "hold_arm":
        if len(args) != 2:
            raise CommandValidationError('robot.hold_arm() expects a static pose name and hold duration in seconds.')
        action = _choice(args[0], "static arm pose", tuple(_ARM_HOLD_ACTION_IDS))
        return {
            "method": method,
            "action": action,
            "action_id": _ARM_HOLD_ACTION_IDS[action],
            "seconds": _number(args[1], "hold duration", 0.1, 10),
        }
    if method == "arm_motion":
        if len(args) != 1:
            raise CommandValidationError("robot.arm_motion() expects one approved motion ID.")
        workspace_id = _text(args[0], "arm motion ID", maximum=128)
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", workspace_id):
            raise CommandValidationError("Arm motion ID is invalid.")
        return {"method": method, "workspace_id": workspace_id}
    if method in {
        "pose", "gesture", "gesture_for", "gesture_for_finish",
        "gesture_while_stop", "gesture_while_finish", "pose_while",
    }:
        if method == "gesture":
            if len(args) not in {2, 3}:
                raise CommandValidationError(
                    "robot.gesture() expects a motion ID and speed, optionally with a cycle count."
                )
            workspace_id = _text(args[0], "arm motion ID", maximum=128)
            if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", workspace_id):
                raise CommandValidationError("Arm motion ID is invalid.")
            if len(args) == 2:
                cycles = 1
                speed_argument = args[1]
            else:
                cycles = _integer_literal(args[1], "gesture cycle count")
                if not 1 <= cycles <= 20:
                    raise CommandValidationError("Gesture cycle count must be from 1 to 20.")
                speed_argument = args[2]
            return {
                "method": method,
                "workspace_id": workspace_id,
                "cycles": cycles,
                "speed_rad_s": _strict_number(
                    speed_argument, "arm speed", 0.000001, MAX_JOINT_SPEED_RAD_PER_SECOND,
                ),
            }
        expected_arguments = {
            "pose": 3,
            "gesture_for": 3,
            "gesture_for_finish": 3,
            "gesture_while_stop": 2,
            "gesture_while_finish": 2,
            "pose_while": 1,
        }[method]
        if len(args) != expected_arguments:
            raise CommandValidationError(
                f"robot.{method}() expects {expected_arguments} argument"
                f"{'' if expected_arguments == 1 else 's'}."
            )
        workspace_id = _text(args[0], "arm motion ID", maximum=128)
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", workspace_id):
            raise CommandValidationError("Arm motion ID is invalid.")
        command = {"method": method, "workspace_id": workspace_id}
        if method == "pose":
            command["hold_seconds"] = _strict_number(args[1], "pose hold duration", 0, 3600)
            command["speed_rad_s"] = _strict_number(
                args[2], "arm speed", 0.000001, MAX_JOINT_SPEED_RAD_PER_SECOND,
            )
        elif method in {"gesture_for", "gesture_for_finish"}:
            command["run_for_seconds"] = _strict_number(args[1], "gesture run duration", 0.01, 3600)
            command["speed_rad_s"] = _strict_number(
                args[2], "arm speed", 0.000001, MAX_JOINT_SPEED_RAD_PER_SECOND,
            )
            if method == "gesture_for_finish":
                command["finish_after_seconds"] = command.pop("run_for_seconds")
        elif method in {"gesture_while_stop", "gesture_while_finish"}:
            command["speed_rad_s"] = _strict_number(
                args[1], "arm speed", 0.000001, MAX_JOINT_SPEED_RAD_PER_SECOND,
            )
        return command

    if method == "simulate_arm_action":
        raise CommandValidationError(
            "robot.simulate_arm_action is simulation-only: the G1 SDK arm preset has no verified stop/cancel path for physical execution."
        )
    if method in {
        "waveleft", "waveleftDegrees", "waveright", "waverightDegrees",
        "raisebotharms", "raisebotharmsDegrees", "raiseleftarm", "raiseleftarmDegrees",
        "raiserightarm", "raiserightarmDegrees", "kickleft", "kickleftDegrees",
        "kickright", "kickrightDegrees", "kneeleft", "kneeright",
    }:
        raise CommandValidationError(
            f"robot.{method} is not enabled for physical execution: the installed high-level G1 SDK does not provide a verified safe action mapping."
        )
    raise CommandValidationError(f"Unknown robot command: {method}")


def _loop_count(node: ast.For) -> int:
    if not isinstance(node.target, ast.Name) or node.orelse:
        raise CommandValidationError("Only simple for/range loops without else branches are allowed.")
    call = node.iter
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != "range" or call.keywords:
        raise CommandValidationError("Loops must use range() with a constant count.")
    values = call.args
    def count_value(value: ast.AST) -> int:
        if not isinstance(value, ast.Constant) or isinstance(value.value, bool) or not isinstance(value.value, int):
            raise CommandValidationError("Loop counts must be integer literals.")
        if not 1 <= value.value <= 20:
            raise CommandValidationError("Loop count must be between 1 and 20.")
        return value.value

    if len(values) == 1:
        start, stop, step = 0, count_value(values[0]), 1
    elif len(values) == 2:
        if not isinstance(values[0], ast.Constant) or values[0].value != 0:
            raise CommandValidationError("Loops must start at zero.")
        start = 0
        stop = count_value(values[1])
        step = 1
    else:
        raise CommandValidationError("Loops must use range(count) or range(0, count).")
    if start != 0 or step != 1:
        raise CommandValidationError("Loops must start at zero and count upward by one.")
    return int(stop)


def _validate_arm_action_release_flow(nodes: list[dict[str, Any]]) -> None:
    def unique_states(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return list({
            (
                state["explicit_hold"],
                round(state["auto_hold_remaining"], 3),
                state["held_gesture"],
            ): state
            for state in states
        }.values())

    def apply(
        program_nodes: list[dict[str, Any]],
        states: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        for node in program_nodes:
            node_type = node.get("type")
            if node_type == "repeat":
                for _ in range(node["times"]):
                    states, conflict = apply(node["body"], states)
                    if conflict:
                        return states, conflict
                continue
            if node_type == "concurrent":
                arm_branch = next(
                    (
                        branch for branch in node["branches"]
                        if any(
                            action.get("method") in _APPROVED_ARM_MOTION_METHODS | {"arm_action", "hold_arm"}
                            for action in branch
                        )
                    ),
                    None,
                )
                arm_actions = [
                    action for action in arm_branch or []
                    if action.get("method") in _APPROVED_ARM_MOTION_METHODS | {"arm_action", "hold_arm"}
                ]
                if arm_actions:
                    arm_states, conflict = apply(arm_branch, [dict(state) for state in states])
                    if conflict:
                        return states, conflict
                    arm_duration = sum(_estimated_duration(action) for action in arm_branch)
                    other_duration = max(
                        (
                            sum(_estimated_duration(action) for action in branch)
                            for branch in node["branches"]
                            if branch is not arm_branch
                        ),
                        default=0.0,
                    )
                    elapsed_after_arm = max(0.0, other_duration - arm_duration)
                    states = unique_states([
                        {
                            **state,
                            "auto_hold_remaining": max(0.0, state["auto_hold_remaining"] - elapsed_after_arm),
                            "held_gesture": (
                                state["held_gesture"]
                                if state["auto_hold_remaining"] > elapsed_after_arm
                                else None
                            ),
                        }
                        for state in arm_states
                    ])
                else:
                    elapsed = max(
                        sum(_estimated_duration(action) for action in branch)
                        for branch in node["branches"]
                    )
                    states = unique_states([
                        {
                            **state,
                            "auto_hold_remaining": max(0.0, state["auto_hold_remaining"] - elapsed),
                            "held_gesture": (
                                state["held_gesture"]
                                if state["auto_hold_remaining"] > elapsed
                                else None
                            ),
                        }
                        for state in states
                    ])
                continue
            if node_type == "condition":
                branch_results = [
                    apply(branch, [dict(state) for state in states])
                    for branch in (node["then"], node["else"])
                ]
                conflict = next((result[1] for result in branch_results if result[1]), None)
                if conflict:
                    return states, conflict
                states = unique_states([
                    state
                    for branch_states, _ in branch_results
                    for state in branch_states
                ])
                continue
            if node_type is not None or node.get("method") not in (
                _APPROVED_ARM_MOTION_METHODS | {"arm_action", "hold_arm"}
            ):
                duration = _estimated_duration(node) if node_type is None else 0
                states = unique_states([
                    {
                        **state,
                        "auto_hold_remaining": max(0.0, state["auto_hold_remaining"] - duration),
                        "held_gesture": (
                            state["held_gesture"]
                            if state["auto_hold_remaining"] > duration
                            else None
                        ),
                    }
                    for state in states
                ])
                continue

            next_states = []
            for state in states:
                if node["method"] in _APPROVED_ARM_MOTION_METHODS:
                    if state["explicit_hold"] is not None:
                        return states, {
                            "previous_action": state["explicit_hold"],
                            "next_action": node["method"],
                            "explicit": True,
                        }
                    if state["auto_hold_remaining"] > 0:
                        return states, {
                            "previous_action": state["held_gesture"],
                            "next_action": node["method"],
                            "remaining": state["auto_hold_remaining"],
                        }
                    next_states.append(state)
                    continue
                action = node["action"]
                if node["method"] == "arm_action" and action == "release arm":
                    next_states.append({
                        "explicit_hold": None,
                        "auto_hold_remaining": 0.0,
                        "held_gesture": None,
                    })
                    continue
                if state["explicit_hold"] is not None:
                    return states, {
                        "previous_action": state["explicit_hold"],
                        "next_action": action,
                        "explicit": True,
                    }
                if state["auto_hold_remaining"] > 0:
                    return states, {
                        "previous_action": state["held_gesture"],
                        "next_action": action,
                        "remaining": state["auto_hold_remaining"],
                    }
                if node["method"] == "hold_arm":
                    next_states.append({
                        "explicit_hold": action,
                        "auto_hold_remaining": 0.0,
                        "held_gesture": None,
                    })
                elif action in _ARM_ACTIONS_THAT_MAY_HOLD:
                    next_states.append({
                        "explicit_hold": None,
                        "auto_hold_remaining": _LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS,
                        "held_gesture": action,
                    })
                else:
                    next_states.append({
                        **state,
                        "auto_hold_remaining": max(
                            0.0,
                            state["auto_hold_remaining"] - _estimated_duration(node),
                        ),
                    })
            states = unique_states(next_states)
        return states, None

    _, conflict = apply(nodes, [{
        "explicit_hold": None,
        "auto_hold_remaining": 0.0,
        "held_gesture": None,
    }])
    if not conflict:
        return
    if conflict.get("explicit"):
        raise CommandValidationError(
            f'Cannot submit or run this Legacy sequence: the {conflict["previous_action"]} pose is intentionally held. '
            f'The arm action "{conflict["next_action"]}" cannot run until robot.arm_action("release arm") is used '
            "to release the pose."
        )
    raise CommandValidationError(
        f'Cannot submit or run this Legacy sequence: the {conflict["previous_action"]} gesture is still active '
        f'for about {conflict["remaining"]:.1f} more seconds. The arm action "{conflict["next_action"]}" cannot '
        'run during that 20-second hold. Wait for the gesture to return to its default position or request '
        f'robot.arm_action("release arm") before "{conflict["next_action"]}".'
    )


def parse_robot_program(code: str) -> list[dict[str, Any]]:
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as error:
        raise CommandValidationError(f"Invalid command syntax on line {error.lineno}: {error.msg}") from error

    def contains_condition(nodes: list[dict[str, Any]]) -> bool:
        return any(
            node.get("type") == "condition"
            or (node.get("type") == "repeat" and contains_condition(node["body"]))
            or (
                node.get("type") == "concurrent"
                and any(contains_condition(branch) for branch in node["branches"])
            )
            for node in nodes
        )

    def visit(
        statements: list[ast.stmt],
        depth: int = 0,
        boolean_variables: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        if depth > 5:
            raise CommandValidationError("Programs may be nested at most five levels.")
        assigned_booleans = set() if boolean_variables is None else boolean_variables
        nodes: list[dict[str, Any]] = []
        for statement in statements:
            if isinstance(statement, ast.For):
                count = _loop_count(statement)
                loop_variables = set(assigned_booleans)
                nested = visit(statement.body, depth + 1, loop_variables)
                if not nested:
                    raise CommandValidationError("Loops must contain at least one supported command.")
                if contains_condition(nested):
                    nodes.append({"type": "repeat", "times": count, "body": nested})
                else:
                    for _ in range(count):
                        nodes.extend(nested)
                assigned_booleans.update(loop_variables)
            elif isinstance(statement, ast.Assign):
                if (
                    len(statement.targets) != 1
                    or not isinstance(statement.targets[0], ast.Name)
                    or not isinstance(statement.value, ast.Constant)
                    or not isinstance(statement.value.value, bool)
                ):
                    raise CommandValidationError("Only assignments of True or False to one Boolean variable are supported.")
                name = statement.targets[0].id
                assigned_booleans.add(name)
                nodes.append({
                    "type": "boolean_assignment",
                    "name": name,
                    "value": statement.value.value,
                })
            elif isinstance(statement, ast.If):
                variable = None
                sensor_name = None
                operator = None
                threshold_value = None
                if isinstance(statement.test, ast.Name):
                    variable = statement.test.id
                    if variable not in assigned_booleans:
                        raise CommandValidationError(
                            f"Boolean variable {variable!r} must be assigned True or False before use."
                        )
                else:
                    if (
                        not isinstance(statement.test, ast.Compare)
                        or len(statement.test.ops) != 1
                        or len(statement.test.comparators) != 1
                    ):
                        raise CommandValidationError(
                            "Conditions must use an assigned Boolean variable or compare a robot distance sensor with one numeric threshold."
                        )
                    comparison = statement.test
                    sensor = comparison.left
                    if (
                        not isinstance(sensor, ast.Call)
                        or not isinstance(sensor.func, ast.Attribute)
                        or not isinstance(sensor.func.value, ast.Name)
                        or sensor.func.value.id != "robot"
                        or sensor.func.attr not in {"front_distance_m", "rear_distance_m"}
                        or sensor.args
                        or sensor.keywords
                    ):
                        raise CommandValidationError(
                            "Distance conditions may only read robot.front_distance_m() or robot.rear_distance_m()."
                        )
                    operator_map = {
                        ast.Lt: "<",
                        ast.LtE: "<=",
                        ast.Gt: ">",
                        ast.GtE: ">=",
                        ast.Eq: "==",
                        ast.NotEq: "!=",
                    }
                    operator = operator_map.get(type(comparison.ops[0]))
                    threshold = comparison.comparators[0]
                    if operator is None:
                        raise CommandValidationError(
                            "Distance conditions support <, <=, >, >=, ==, and != comparisons only."
                        )
                    if (
                        not isinstance(threshold, ast.Constant)
                        or isinstance(threshold.value, bool)
                        or not isinstance(threshold.value, (int, float))
                        or not math.isfinite(float(threshold.value))
                        or not 0.1 <= float(threshold.value) <= 40
                    ):
                        raise CommandValidationError(
                            "Distance thresholds must be numeric literals between 0.1 and 40 meters."
                        )
                    sensor_name = sensor.func.attr
                    threshold_value = float(threshold.value)
                if not statement.body:
                    raise CommandValidationError("Condition then-branches must contain at least one supported statement.")
                if any(isinstance(item, ast.If) for item in statement.orelse):
                    raise CommandValidationError("elif is not supported; use a single if/else condition.")
                then_nodes = visit(statement.body, depth + 1, set(assigned_booleans))
                else_nodes = visit(statement.orelse, depth + 1, set(assigned_booleans))
                condition = {"type": "condition", "then": then_nodes, "else": else_nodes}
                if variable is not None:
                    condition["variable"] = variable
                else:
                    condition.update({
                        "sensor": sensor_name,
                        "operator": operator,
                        "threshold": threshold_value,
                    })
                nodes.append(condition)
            elif isinstance(statement, ast.With):
                context = (
                    statement.items[0].context_expr
                    if len(statement.items) == 1
                    and statement.items[0].optional_vars is None
                    else None
                )
                if (
                    not isinstance(context, ast.Call)
                    or not isinstance(context.func, ast.Attribute)
                    or not isinstance(context.func.value, ast.Name)
                    or context.func.value.id != "robot"
                    or context.func.attr != "concurrent"
                    or context.args
                    or context.keywords
                ):
                    raise CommandValidationError("Only with robot.concurrent(): blocks are supported.")
                explicit_sequences = all(
                    isinstance(branch, ast.With)
                    and len(branch.items) == 1
                    and branch.items[0].optional_vars is None
                    and isinstance(branch.items[0].context_expr, ast.Call)
                    and isinstance(branch.items[0].context_expr.func, ast.Attribute)
                    and isinstance(branch.items[0].context_expr.func.value, ast.Name)
                    and branch.items[0].context_expr.func.value.id == "robot"
                    and branch.items[0].context_expr.func.attr == "sequence"
                    and not branch.items[0].context_expr.args
                    and not branch.items[0].context_expr.keywords
                    for branch in statement.body
                )
                if explicit_sequences:
                    if len(statement.body) != 2:
                        raise CommandValidationError(
                            "A concurrent block must contain exactly two robot.sequence() blocks."
                        )
                    branches = [
                        visit(branch.body, depth + 2, set(assigned_booleans))
                        for branch in statement.body
                    ]
                else:
                    actions = visit(statement.body, depth + 1, set(assigned_booleans))
                    if len(actions) != 2:
                        raise CommandValidationError(
                            "A concurrent block must contain two commands or two robot.sequence() blocks."
                        )
                    branches = [[action] for action in actions]
                if any(
                    not branch
                    or any(action.get("type") is not None for action in branch)
                    for branch in branches
                ):
                    raise CommandValidationError(
                        "Concurrent sequences must contain simple robot commands."
                    )
                locomotion_methods = {
                    "walk", "backward", "slowwalk", "fastwalk",
                    "walktime", "backwardtime", "slowwalktime", "fastwalktime",
                    "sidestep", "turn", "turn_around_180",
                }
                arm_methods = _APPROVED_ARM_MOTION_METHODS | {"arm_action", "hold_arm"}
                posture_methods = {"stand", *_POSTURE_TRANSITION_FSM_IDS}
                branch_resources = []
                for branch in branches:
                    methods = [action["method"] for action in branch]
                    if any(method in posture_methods for method in methods):
                        raise CommandValidationError("Concurrent blocks cannot include posture commands.")
                    resources = {
                        resource
                        for resource, resource_methods in (
                            ("arm", arm_methods),
                            ("locomotion", locomotion_methods),
                        )
                        if any(method in resource_methods for method in methods)
                    }
                    if len(resources) > 1:
                        raise CommandValidationError(
                            "A concurrent sequence cannot mix arm and locomotion commands."
                        )
                    if any(
                        method in {"pose_while", "gesture_while_stop", "gesture_while_finish"}
                        for method in methods
                    ) and len(branch) != 1:
                        raise CommandValidationError(
                            "Concurrent hold commands must be the only command in their sequence."
                        )
                    branch_resources.append(resources)
                if sum("locomotion" in resources for resources in branch_resources) > 1:
                    raise CommandValidationError("Concurrent blocks cannot run two locomotion sequences at once.")
                if sum("arm" in resources for resources in branch_resources) > 1:
                    raise CommandValidationError("Concurrent blocks cannot run two arm sequences at once.")
                if not any(branch_resources):
                    raise CommandValidationError(
                        "A concurrent block must include an arm or locomotion command."
                    )
                nodes.append({"type": "concurrent", "branches": branches})
            else:
                nodes.append(_validate_call(statement))
        return nodes

    nodes = visit(tree.body)
    if not nodes:
        raise CommandValidationError("Program contains no robot commands.")

    def validate_arm_concurrent_context(program_nodes: list[dict[str, Any]], concurrent_branch: bool = False) -> None:
        for node in program_nodes:
            if node.get("method") == "pose_while" and not concurrent_branch:
                raise CommandValidationError("robot.pose_while() must be used inside with robot.concurrent().")
            if node.get("method") in {"gesture_while_stop", "gesture_while_finish"} and not concurrent_branch:
                raise CommandValidationError(
                    f"robot.{node['method']}() must be used inside with robot.concurrent()."
                )
            node_type = node.get("type")
            if node_type == "concurrent":
                for branch in node["branches"]:
                    validate_arm_concurrent_context(branch, concurrent_branch=True)
            elif node_type == "repeat":
                validate_arm_concurrent_context(node["body"])
            elif node_type == "condition":
                validate_arm_concurrent_context(node["then"])
                validate_arm_concurrent_context(node["else"])

    validate_arm_concurrent_context(nodes)

    def path_command_count(program_nodes: list[dict[str, Any]]) -> int:
        count = 0
        for node in program_nodes:
            if node.get("type") == "boolean_assignment":
                continue
            if node.get("type") not in {"repeat", "condition"}:
                count += (
                    sum(path_command_count(branch) for branch in node["branches"])
                    if node.get("type") == "concurrent"
                    else 1
                )
            elif node["type"] == "repeat":
                count += node["times"] * path_command_count(node["body"])
            else:
                count += max(
                    path_command_count(node["then"]),
                    path_command_count(node["else"]),
                )
        return count

    command_count = path_command_count(nodes)
    if command_count == 0:
        raise CommandValidationError("Program contains no robot commands.")
    if command_count > _MAX_EXPANDED_COMMANDS:
        raise CommandValidationError(f"Programs may contain at most {_MAX_EXPANDED_COMMANDS} expanded commands.")
    _validate_arm_action_release_flow(nodes)
    return nodes


def _command_locomotion_velocity(
    command: dict[str, Any],
) -> tuple[float, float, float] | None:
    method = command.get("method")
    if method in {"turn", "turn_around_180"}:
        yaw = _TURN_COMMAND_RADIANS_PER_SECOND * (
            1 if command["direction"] == "left" else -1
        )
        vx, vy = (
            _RIGHT_90_TURN_PIVOT_CORRECTION_VELOCITY
            if command["direction"] == "right" and command["degrees"] == 90
            else (0.0, 0.0)
        )
        return vx, vy, yaw
    if method == "sidestep":
        lateral_speed = 0.2 * (1 if command["direction"] == "left" else -1)
        yaw = (
            _LEFT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND
            if command["direction"] == "left"
            else _RIGHT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND
        )
        return 0.0, lateral_speed, yaw
    if method in {
        "walk", "backward", "slowwalk", "fastwalk",
        "walktime", "backwardtime", "slowwalktime", "fastwalktime",
    }:
        speed = (
            0.2 if method.startswith("slow")
            else 0.8 if method.startswith("fast")
            else _FORWARD_METERS_PER_SECOND
        )
        if method in {"backward", "backwardtime"}:
            speed *= -1
            yaw = (
                _BACKWARD_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND
                if method == "backwardtime"
                else _BACKWARD_STEP_YAW_COMPENSATION_RADIANS_PER_SECOND
            )
        elif method == "slowwalktime":
            yaw = _SLOWWALK_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND
        elif method in {"fastwalk", "fastwalktime"}:
            yaw = _FASTWALK_YAW_COMPENSATION_RADIANS_PER_SECOND
        else:
            yaw = _FORWARD_YAW_COMPENSATION_RADIANS_PER_SECOND
        return speed, 0.0, yaw
    return None


def _estimated_duration(
    command: dict[str, Any],
    *,
    apply_startup_compensation: bool = False,
) -> float:
    method = command["method"]
    if method in _APPROVED_ARM_MOTION_METHODS:
        return float(command.get(
            "hold_seconds",
            command.get("run_for_seconds", command.get("finish_after_seconds", 0.0)),
        ))
    if method == "wait":
        return command["seconds"]
    if method == "say":
        return len(command["text"]) / 12
    if method in {"stand", *_POSTURE_TRANSITION_FSM_IDS, "getfsm", "getactions", "getvolume", "setvolume", "led", "playstop"}:
        return 0
    if method == "arm_action":
        return _ARM_ACTION_REQUEST_SPACING_SECONDS
    if method == "hold_arm":
        return max(_ARM_ACTION_REQUEST_SPACING_SECONDS, command["seconds"])
    if method in {"turn", "turn_around_180"}:
        angle_radians = math.radians(command["degrees"])
        estimated_rate = _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND_BY_COMMAND.get(
            (command["direction"], command["degrees"]),
            _TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND,
        )
        duration = angle_radians / estimated_rate
        if apply_startup_compensation and command["degrees"] <= 15:
            yaw_acceleration = configured_velocity_slew_limits().yaw_radps2
            duration = max(duration, math.sqrt(angle_radians / yaw_acceleration))
        return duration
    if method == "sidestep":
        speed = _ESTIMATED_SIDESTEP_SPEEDS_METERS_PER_SECOND[command["direction"]]
        return command["steps"] * _STEP_METERS / speed
    if method.endswith("time"):
        return command["seconds"]
    if method == "fastwalk":
        target_distance = command["steps"] * _STEP_METERS
        return (
            target_distance + _FAST_STEP_STARTUP_DISTANCE_LOSS_METERS
        ) / _FAST_STEP_ESTIMATED_SPEED_METERS_PER_SECOND
    target_distance = command["steps"] * _STEP_METERS
    if (
        apply_startup_compensation
        and command["steps"] == 1
        and method in {"walk", "backward"}
    ):
        target_distance += _STEP_STARTUP_DISTANCE_LOSS_METERS
    return target_distance / _ESTIMATED_STEP_SPEEDS_METERS_PER_SECOND[method]


def connect_robot(interface: str) -> dict[str, Any]:
    global _client, _arm_client, _audio_client, _connected_interface
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,32}", interface):
        raise HTTPException(status_code=400, detail="Network interface name is invalid.")
    if _run_lock.locked():
        raise HTTPException(status_code=409, detail="Cannot reconnect while a robot program is running.")

    try:
        domain = int(os.getenv("UNITREE_DOMAIN_ID", "0"))
    except ValueError as error:
        raise HTTPException(status_code=500, detail="UNITREE_DOMAIN_ID must be an integer.") from error

    _start_connection_log(interface, domain)
    stop_low_state_subscriber()
    try:
        from unitree_sdk2py.core.channel import ChannelFactoryInitialize
        from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
        from unitree_sdk2py.g1.arm.g1_arm_action_client import G1ArmActionClient
        from unitree_sdk2py.g1.audio.g1_audio_client import AudioClient
    except ImportError as error:
        _log_event("connection_failed", error=str(error))
        raise HTTPException(
            status_code=503,
            detail="Unitree SDK2 Python is not installed on this backend host. Deploy this backend on the G1 computer and install the supported SDK.",
        ) from error

    try:
        ChannelFactoryInitialize(domain, interface)
        client = LocoClient()
        client.SetTimeout(10.0)
        result = client.Init()
        if result not in (None, 0):
            raise RuntimeError(f"G1 locomotion client initialization failed with code {result}.")
        probe = client.GetFsmId()
        probe_code = probe[0] if isinstance(probe, tuple) else probe
        if probe_code not in (None, 0):
            raise RuntimeError(f"G1 locomotion RPC probe failed with code {probe_code}.")
        arm_client = G1ArmActionClient()
        arm_client.SetTimeout(10.0)
        arm_result = arm_client.Init()
        if arm_result not in (None, 0):
            raise RuntimeError(f"G1 arm-action client initialization failed with code {arm_result}.")
        audio_client = AudioClient()
        audio_client.SetTimeout(10.0)
        audio_result = audio_client.Init()
        if audio_result not in (None, 0):
            raise RuntimeError(f"G1 audio client initialization failed with code {audio_result}.")
    except Exception as error:
        _client = None
        _arm_client = None
        _audio_client = None
        _connected_interface = None
        _log_event("connection_failed", error=str(error))
        raise HTTPException(status_code=502, detail=f"Could not initialize the G1 locomotion SDK: {error}") from error

    _log_event("connected", interface=interface, domain=domain)
    _client = client
    _arm_client = arm_client
    _audio_client = audio_client
    _connected_interface = interface
    return {
        "status": "connected",
        "interface": interface,
        "domain": domain,
        "distanceSensor": distance_sensor_status(),
        "capabilities": {
            "locomotion": True,
            "armActions": True,
            "armActionsReadOnly": False,
            "audio": True,
        },
        "logFile": str(_connection_log_path),
    }


def robot_status() -> dict[str, Any]:
    return {
        "status": "connected" if _client is not None else "disconnected",
        "interface": _connected_interface,
        "sdkAvailable": _client is not None,
        "capabilities": {
            "locomotion": _client is not None,
            "armActions": _arm_client is not None,
            "armActionsReadOnly": False,
            "audio": _audio_client is not None,
        },
        "running": _run_lock.locked(),
    }


def probe_locomotion_fsm() -> dict[str, Any]:
    if _client is None:
        return {
            "status": "unavailable",
            "error": "Connect the Legacy SDK before probing locomotion state.",
        }
    started_at = time.perf_counter()
    try:
        response = _client.GetFsmId()
    except Exception as error:
        return {
            "status": "error",
            "error": str(error),
            "elapsed_ms": round((time.perf_counter() - started_at) * 1000, 2),
        }
    elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)
    if not isinstance(response, tuple) or len(response) != 2:
        return {
            "status": "error",
            "error": "G1 GetFsmId returned an invalid response.",
            "elapsed_ms": elapsed_ms,
        }
    result, fsm_id = response
    if result not in (None, 0):
        return {
            "status": "error",
            "error_code": result,
            "elapsed_ms": elapsed_ms,
        }
    if isinstance(fsm_id, bool) or not isinstance(fsm_id, int):
        return {
            "status": "error",
            "error": "G1 GetFsmId returned an invalid FSM identifier.",
            "elapsed_ms": elapsed_ms,
        }
    return {
        "status": "ok",
        "fsm_id": fsm_id,
        "elapsed_ms": elapsed_ms,
    }


def send_legacy_mode_input(mode: str, operator_confirmed_stable: bool = False) -> dict[str, Any]:
    if not isinstance(mode, str) or mode not in _LEGACY_MODE_INPUTS:
        raise HTTPException(status_code=400, detail="Legacy robot mode is not supported.")
    if operator_confirmed_stable is not True:
        raise HTTPException(
            status_code=400,
            detail="Confirm the robot is stable, the movement area is clear, and the emergency stop is reachable.",
        )
    if _client is None:
        raise HTTPException(status_code=409, detail="Connect the Legacy G1 SDK before requesting a mode transition.")
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Another robot operation is running.")

    try:
        try:
            from unitree_sdk2py.core.channel import ChannelPublisher
            from unitree_sdk2py.idl.unitree_go.msg.dds_ import WirelessController_
            from unitree_sdk2py.idl.default import unitree_go_msg_dds__WirelessController_
        except ImportError as error:
            raise HTTPException(
                status_code=503,
                detail=f"Unitree wireless-controller DDS support is unavailable: {error}",
            ) from error

        publisher = ChannelPublisher("rt/wirelesscontroller", WirelessController_)
        publisher.Init()
        try:
            for _ in range(_WIRELESS_CONTROLLER_PULSE_FRAMES):
                message = unitree_go_msg_dds__WirelessController_()
                message.keys = _LEGACY_MODE_INPUTS[mode]
                publisher.Write(message)
                time.sleep(_WIRELESS_CONTROLLER_PUBLISH_PERIOD_SECONDS)
        finally:
            release_message = unitree_go_msg_dds__WirelessController_()
            release_message.keys = 0
            publisher.Write(release_message)
    except HTTPException:
        raise
    except Exception as error:
        _log_event("legacy_mode_input_failed", mode=mode, error=str(error))
        raise HTTPException(
            status_code=502,
            detail=f"Could not send the Legacy handheld mode input: {error}",
        ) from error
    finally:
        _run_lock.release()

    _log_event("legacy_mode_input_sent", mode=mode, button_bits=_LEGACY_MODE_INPUTS[mode])
    return {
        "status": "input_sent",
        "mode": mode,
        "button_bits": _LEGACY_MODE_INPUTS[mode],
        "physical_state_verified": False,
    }


def _sdk_result(result: Any, operation: str) -> None:
    if result not in (None, 0):
        raise RuntimeError(f"G1 SDK operation {operation} failed with code {result}.")


def _validate_safe_mode_commands(nodes: list[dict[str, Any]]) -> None:
    for node in nodes:
        if node.get("type") == "repeat":
            _validate_safe_mode_commands(node["body"])
        elif node.get("type") == "concurrent":
            for branch in node["branches"]:
                _validate_safe_mode_commands(branch)
        elif node.get("type") == "condition" or node.get("variable") is not None:
            _validate_safe_mode_commands(node["then"])
            _validate_safe_mode_commands(node["else"])


def _safe_mode_arm_block_reason(margin_m: float) -> str | None:
    for sector, sample_reader in (
        ("front", get_front_distance_sample),
        ("rear", get_rear_distance_sample),
    ):
        try:
            sample = sample_reader()
            if obstacle_within_margin(sample, margin_m):
                clearance = sample.get("distance_m")
                return f"{sector} obstacle is within the {margin_m:.2f} m Safe Mode margin ({clearance:.2f} m)."
        except DistanceSensorError as error:
            return f"{sector} obstacle sensing is unavailable: {error}"
    try:
        obstacle = registered_arm_obstacle(current_navigation_safety_snapshot())
    except DistanceSensorError as error:
        return f"Registered arm-envelope sensing is unavailable: {error}"
    if obstacle:
        return obstacle["reason"]
    return None


def _safe_mode_movement_obstacle(
    vx: float,
    vy: float,
    vyaw: float,
    margin_m: float,
    horizon_s: float,
) -> dict[str, Any] | None:
    if abs(vx) > 0.001:
        sector = "front" if vx > 0 else "rear"
        sample_reader = get_front_distance_sample if vx > 0 else get_rear_distance_sample
        sample = sample_reader()
        if obstacle_within_margin(sample, margin_m):
            return {
                "sector": sector,
                "distance_m": sample.get("distance_m"),
                "stop_margin_m": margin_m,
                "reason": (
                    f"{sector} clearance {sample.get('distance_m'):.2f} m "
                    f"reached the {margin_m:.2f} m stop margin."
                ),
            }
    obstacle = registered_base_obstacle(
        current_navigation_safety_snapshot(),
        vx,
        vy,
        vyaw,
        horizon_s,
        margin_m,
    )
    if not obstacle:
        return None
    return {
        "sector": "registered",
        "distance_m": obstacle["distance_m"],
        "stop_margin_m": margin_m,
        "reason": obstacle["reason"],
    }


def _heading_hold_yaw_rate(target_yaw_rad: float, current_yaw_rad: float) -> float:
    error = math.atan2(
        math.sin(target_yaw_rad - current_yaw_rad),
        math.cos(target_yaw_rad - current_yaw_rad),
    )
    if abs(error) <= _HEADING_HOLD_DEADBAND_RADIANS:
        return 0.0
    return max(
        -_HEADING_HOLD_MAX_YAW_RATE,
        min(_HEADING_HOLD_MAX_YAW_RATE, _HEADING_HOLD_GAIN * error),
    )


def _turn_to_heading_yaw_rate(
    target_yaw_rad: float,
    current_yaw_rad: float,
    preferred_direction: int | None = None,
) -> float:
    error = math.atan2(
        math.sin(target_yaw_rad - current_yaw_rad),
        math.cos(target_yaw_rad - current_yaw_rad),
    )
    if (
        preferred_direction is not None
        and abs(abs(error) - math.pi) <= 1e-6
    ):
        error = math.copysign(math.pi, preferred_direction)
    if abs(error) <= _TURN_HEADING_DEADBAND_RADIANS:
        return 0.0
    magnitude = min(
        _TURN_COMMAND_RADIANS_PER_SECOND,
        max(_TURN_HEADING_MIN_YAW_RATE, _TURN_HEADING_GAIN * abs(error)),
    )
    return math.copysign(magnitude, error)


def _move(
    vx: float,
    vy: float,
    vyaw: float,
    seconds: float,
    *,
    initial_velocity: tuple[float, float, float] = (0.0, 0.0, 0.0),
    continue_to_next: bool = False,
    safe_mode: bool = False,
    safe_mode_stop_margin_m: float = SAFE_MODE_STOP_MARGIN_METERS,
    heading_target_rad: float | None = None,
    turn_target_yaw_rad: float | None = None,
    heading_reader: Callable[[], float | None] | None = None,
    on_heading_feedback_warning: Callable[[str], None] | None = None,
) -> tuple[dict[str, Any] | None, tuple[float, float, float]]:
    if _client is None:
        raise HTTPException(status_code=409, detail="Connect the G1 SDK before running a robot program.")
    if heading_target_rad is not None and (
        not math.isfinite(heading_target_rad) or heading_reader is None
    ):
        raise HTTPException(status_code=400, detail="Heading feedback configuration is invalid.")
    if turn_target_yaw_rad is not None and (
        not math.isfinite(turn_target_yaw_rad) or heading_reader is None
    ):
        raise HTTPException(status_code=400, detail="Turn heading feedback configuration is invalid.")
    turn_started_at = time.monotonic()
    nominal_deadline = turn_started_at + seconds
    turn_deadline = turn_started_at + max(
        seconds + _TURN_HEADING_TIMEOUT_MARGIN_SECONDS,
        seconds * 1.25,
    )
    turn_feedback_lost = False
    turn_target_reached = False
    try:
        slew_limits = configured_velocity_slew_limits()
    except ValueError as error:
        raise HTTPException(status_code=503, detail=f"Invalid G1 velocity slew configuration: {error}") from error
    preserved_velocity = False
    feedback_fallback_reported = False
    try:
        if safe_mode:
            initial_obstacle = _safe_mode_movement_obstacle(
                vx, vy, vyaw, safe_mode_stop_margin_m, min(seconds, 0.2)
            )
            if initial_obstacle:
                _log_event("safe_mode_motion_stopped", **initial_obstacle)
                return initial_obstacle, (0.0, 0.0, 0.0)
        deadline = turn_deadline if turn_target_yaw_rad is not None else nominal_deadline
        previous_velocity = initial_velocity
        previous_update = time.monotonic()
        refresh_interval = _SAFE_MODE_POLL_INTERVAL_SECONDS if safe_mode else 0.05
        while True:
            if _stop_requested.is_set():
                break
            now = time.monotonic()
            moving_deadline = (
                nominal_deadline
                if turn_target_yaw_rad is not None and turn_feedback_lost
                else deadline
            )
            moving = now < moving_deadline
            if not moving and (
                previous_velocity == (0.0, 0.0, 0.0)
                or (continue_to_next and turn_target_yaw_rad is None)
            ):
                preserved_velocity = continue_to_next and turn_target_yaw_rad is None
                break
            target_yaw_rate = vyaw
            movement_scale = 1.0
            if moving and turn_target_yaw_rad is not None and heading_reader is not None:
                if turn_feedback_lost:
                    moving = now < nominal_deadline
                else:
                    current_yaw = heading_reader()
                    if current_yaw is None:
                        turn_feedback_lost = True
                        reason = "Fresh IMU yaw became unavailable during the turn; continuing with calibrated open-loop timing."
                        _log_event("heading_feedback_fallback", reason=reason)
                        if on_heading_feedback_warning is not None:
                            on_heading_feedback_warning(reason)
                        moving = now < nominal_deadline
                    else:
                        target_yaw_rate = _turn_to_heading_yaw_rate(
                            turn_target_yaw_rad,
                            current_yaw,
                            preferred_direction=1 if vyaw > 0 else -1,
                        )
                        if target_yaw_rate == 0.0:
                            turn_target_reached = True
                            break
                        if vyaw != 0.0:
                            movement_scale = target_yaw_rate / vyaw
            elif moving and heading_target_rad is not None and heading_reader is not None:
                current_yaw = heading_reader()
                if current_yaw is None:
                    if not feedback_fallback_reported:
                        feedback_fallback_reported = True
                        reason = "Fresh IMU yaw became unavailable during motion; using calibrated open-loop correction."
                        _log_event("heading_feedback_fallback", reason=reason)
                        if on_heading_feedback_warning is not None:
                            on_heading_feedback_warning(reason)
                else:
                    target_yaw_rate = _heading_hold_yaw_rate(heading_target_rad, current_yaw)
            target_velocity = (
                (vx * movement_scale, vy * movement_scale, target_yaw_rate)
                if moving
                else (0.0, 0.0, 0.0)
            )
            if safe_mode:
                checked_velocity = target_velocity if moving else previous_velocity
                obstacle = _safe_mode_movement_obstacle(
                    *checked_velocity,
                    safe_mode_stop_margin_m,
                    min(0.2, max(0.05, deadline - now)),
                )
                if obstacle:
                    _log_event("safe_mode_motion_stopped", **obstacle)
                    return obstacle, (0.0, 0.0, 0.0)
            current_velocity = slew_velocity(
                previous_velocity,
                target_velocity,
                min(refresh_interval, max(0.0, now - previous_update)),
                slew_limits,
            )
            _sdk_result(
                _client.SetVelocity(*current_velocity, _CONTINUOUS_MOVE_DURATION),
                "SetVelocity",
            )
            previous_velocity = current_velocity
            previous_update = now
            if not moving and current_velocity == (0.0, 0.0, 0.0):
                break
            time.sleep(min(
                refresh_interval,
                max(0, deadline - now) if moving else 0.05,
            ))
    except DistanceSensorError as error:
        _log_event("safe_mode_sensor_failed", error=str(error))
        raise HTTPException(
            status_code=503,
            detail=f"Safe Mode stopped the G1 because live distance sensing failed: {error}",
        ) from error
    finally:
        if not preserved_velocity:
            _sdk_result(_client.SetVelocity(0.0, 0.0, 0.0, 1.0), "StopMove")
    if (
        turn_target_yaw_rad is not None
        and not turn_target_reached
        and not turn_feedback_lost
        and not _stop_requested.is_set()
        and time.monotonic() >= deadline
    ):
        reason = "IMU-guided turn did not reach the requested heading before its safety timeout; movement stopped."
        _log_event("heading_feedback_turn_timeout", reason=reason)
        if on_heading_feedback_warning is not None:
            on_heading_feedback_warning(reason)
    if _stop_requested.is_set():
        raise HTTPException(status_code=409, detail="Robot program stopped by teacher.")
    return None, previous_velocity if preserved_velocity else (0.0, 0.0, 0.0)


def _require_locomotion_ready(*, keep_low_state_active: bool = False) -> None:
    if _client is None:
        raise HTTPException(status_code=409, detail="Connect the G1 SDK before running a robot program.")
    try:
        if not keep_low_state_active:
            stop_low_state_subscriber()
        for attempt in range(2):
            response = _client.GetFsmId()
            if not isinstance(response, tuple) or len(response) != 2:
                raise RuntimeError("G1 GetFsmId returned an invalid response; locomotion command was not sent.")
            result, fsm_id = response
            if result == _RPC_CLIENT_API_TIMEOUT and attempt == 0:
                _log_event("locomotion_fsm_probe_timeout_retry", error_code=result)
                time.sleep(0.1)
                continue
            if result == _RPC_CLIENT_API_TIMEOUT:
                raise RuntimeError(
                    "G1 SDK GetFsmId timed out twice (RPC error 3104); "
                    "no locomotion command was sent. Check the SDK network/controller connection and reconnect."
                )
            _sdk_result(result, "GetFsmId")
            break
    except Exception as error:
        raise RuntimeError(f"Could not verify G1 locomotion mode before walking: {error}") from error
    if isinstance(fsm_id, bool) or not isinstance(fsm_id, int):
        raise RuntimeError("G1 GetFsmId returned an invalid FSM ID; locomotion command was not sent.")
    if fsm_id != 500:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Locomotion command was not sent because the G1 is in FSM {fsm_id}, not walking-ready FSM 500. "
                "Use robot.stand() and wait for that transition to finish before walking."
            ),
        )


def _prepare_locomotion_ready() -> None:
    if _client is None:
        raise HTTPException(status_code=409, detail="Connect the G1 SDK before preparing locomotion.")

    def read_fsm_id() -> int | None:
        response = _client.GetFsmId()
        if not isinstance(response, tuple) or len(response) != 2:
            raise RuntimeError("G1 GetFsmId returned an invalid response; locomotion was not started.")
        result, fsm_id = response
        if result == _RPC_CLIENT_API_TIMEOUT:
            return None
        _sdk_result(result, "GetFsmId")
        if isinstance(fsm_id, bool) or not isinstance(fsm_id, int):
            raise RuntimeError("G1 GetFsmId returned an invalid FSM ID; locomotion was not started.")
        return fsm_id

    try:
        stop_low_state_subscriber()
        fsm_id = read_fsm_id()
        if fsm_id is None:
            time.sleep(0.1)
            fsm_id = read_fsm_id()
        if fsm_id == 500:
            return
        if fsm_id is None:
            raise HTTPException(
                status_code=502,
                detail="G1 GetFsmId timed out twice; automatic locomotion preparation was not started.",
            )

        _sdk_result(_client.SetFsmId(500), "Start")
        deadline = time.monotonic() + 20
        while True:
            if _stop_requested.is_set():
                raise HTTPException(
                    status_code=409,
                    detail="Locomotion preparation was stopped before the walking-ready state; no movement command was sent.",
                )
            fsm_id = read_fsm_id()
            if fsm_id == 500:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HTTPException(
                    status_code=409,
                    detail="The G1 did not reach walking-ready FSM 500 within 20 seconds; no movement command was sent.",
                )
            _stop_requested.wait(min(0.1, remaining))
    except HTTPException:
        raise
    except Exception as error:
        raise RuntimeError(
            f"Could not prepare the G1 for locomotion; no movement command was sent: {error}"
        ) from error


def navigation_set_velocity(vx: float, vyaw: float) -> dict[str, Any]:
    """Send one short, bounded SDK velocity lease for an owned Nav2 operation."""
    global _navigation_velocity, _navigation_velocity_updated_at
    if (
        not math.isfinite(vx)
        or not math.isfinite(vyaw)
        or abs(vx) > _NAVIGATION_MAX_LINEAR_VELOCITY
        or abs(vyaw) > _NAVIGATION_MAX_YAW_RATE
    ):
        raise HTTPException(status_code=422, detail="Navigation velocity exceeds the bounded SDK limits.")
    if _client is None:
        raise HTTPException(status_code=409, detail="The legacy SDK controller is not connected.")
    if _run_lock.locked():
        raise HTTPException(status_code=409, detail="An SDK program owns locomotion.")
    with _navigation_command_lock:
        _require_locomotion_ready()
        now = time.monotonic()
        elapsed = (
            _NAVIGATION_REFRESH_INTERVAL_SECONDS
            if _navigation_velocity_updated_at is None
            else min(
                _NAVIGATION_REFRESH_INTERVAL_SECONDS,
                max(0.0, now - _navigation_velocity_updated_at),
            )
        )
        try:
            target_velocity = slew_velocity(
                _navigation_velocity,
                (vx, 0.0, vyaw),
                elapsed,
                configured_velocity_slew_limits(),
            )
        except ValueError as error:
            raise HTTPException(
                status_code=503,
                detail=f"Invalid G1 velocity slew configuration: {error}",
            ) from error
        try:
            _sdk_result(
                _client.SetVelocity(*target_velocity, _NAVIGATION_VELOCITY_LEASE_SECONDS),
                "SetVelocity",
            )
        except Exception as error:
            raise HTTPException(status_code=502, detail=f"SDK navigation velocity failed: {error}") from error
        _navigation_velocity = target_velocity
        _navigation_velocity_updated_at = now
    return {"status": "accepted", "lease_seconds": _NAVIGATION_VELOCITY_LEASE_SECONDS}


def stop_navigation_velocity() -> dict[str, Any]:
    """Request the SDK's existing StopMove and require a successful RPC result."""
    global _navigation_velocity, _navigation_velocity_updated_at
    if _client is None:
        raise HTTPException(status_code=409, detail="The legacy SDK controller is not connected; stop is unconfirmed.")
    with _navigation_command_lock:
        try:
            _sdk_result(_client.StopMove(), "StopMove")
        except Exception as error:
            _log_event("safety_stop_failed", error=str(error), source="navigation")
            raise HTTPException(status_code=502, detail=f"SDK navigation stop was not confirmed: {error}") from error
        _navigation_velocity = (0.0, 0.0, 0.0)
        _navigation_velocity_updated_at = None
    return {"status": "stopped", "stop_request_accepted": True, "physical_stop_verified": False}


def _distance_condition_result(sample: dict[str, Any], operator: str, threshold: float) -> bool:
    operators = {
        "<": lambda measured, target: measured < target,
        "<=": lambda measured, target: measured <= target,
        ">": lambda measured, target: measured > target,
        ">=": lambda measured, target: measured >= target,
        "==": lambda measured, target: measured == target,
        "!=": lambda measured, target: measured != target,
    }
    if not sample.get("clear"):
        return operators[operator](float(sample["distance_m"]), threshold)

    minimum_clearance = float(sample["max_range_m"])
    if not math.isfinite(minimum_clearance) or minimum_clearance <= 0:
        raise DistanceSensorError("Clear LiDAR sample did not include a valid minimum clearance.")
    if operator == "<" and minimum_clearance >= threshold:
        return False
    if operator == "<=" and minimum_clearance > threshold:
        return False
    if operator == ">" and minimum_clearance > threshold:
        return True
    if operator == ">=" and minimum_clearance >= threshold:
        return True
    if operator == "==" and minimum_clearance > threshold:
        return False
    if operator == "!=" and minimum_clearance > threshold:
        return True
    raise DistanceSensorError(
        f"No-return LiDAR sample only confirms clearance of at least {minimum_clearance:.2f} m; "
        f"comparison {operator} {threshold:g} m is ambiguous."
    )


def execute_robot_program(
    code: str,
    *,
    arm_motion_provider: Callable[[str], dict[str, Any]] | None = None,
    reset_stop_request: bool = True,
    clear_stop_request: bool = True,
    safe_mode: bool = False,
    safe_mode_stop_margin_m: float = SAFE_MODE_STOP_MARGIN_METERS,
    prepare_locomotion: bool = False,
    include_command_events: bool = False,
    heading_correction_mode: str = "calibrated_open_loop",
) -> dict[str, Any]:
    if heading_correction_mode not in LOCOMOTION_HEADING_CORRECTION_MODES:
        raise HTTPException(status_code=422, detail="Locomotion heading correction mode is invalid.")
    try:
        commands = parse_robot_program(code)
    except CommandValidationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    def find_arm_motion_commands(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        found = []
        for node in nodes:
            if node.get("method") in _APPROVED_ARM_MOTION_METHODS:
                found.append(node)
            elif node.get("type") == "repeat":
                found.extend(find_arm_motion_commands(node["body"]))
            elif node.get("type") == "condition":
                found.extend(find_arm_motion_commands(node["then"]))
                found.extend(find_arm_motion_commands(node["else"]))
            elif node.get("type") == "concurrent":
                for branch in node["branches"]:
                    found.extend(find_arm_motion_commands(branch))
        return found

    arm_motion_commands = find_arm_motion_commands(commands)
    arm_workspaces: dict[str, dict[str, Any]] = {}
    if arm_motion_commands:
        if safe_mode:
            raise HTTPException(status_code=409, detail="Approved arm motions are unavailable while Safe Mode is active.")
        if arm_motion_provider is None:
            raise HTTPException(status_code=409, detail="Approved arm motion data is unavailable.")
        for arm_command in arm_motion_commands:
            workspace_id = arm_command["workspace_id"]
            if workspace_id in arm_workspaces:
                continue
            workspace = arm_motion_provider(workspace_id)
            if not isinstance(workspace, dict) or workspace.get("id") != workspace_id:
                raise HTTPException(status_code=409, detail="The published arm motion is unavailable.")
            if arm_command["method"] != "arm_motion" and (
                workspace.get("motion_type") not in {"pose", "gesture"}
                or not isinstance(workspace.get("return_transition_seconds"), (int, float))
                or isinstance(workspace.get("return_transition_seconds"), bool)
            ):
                raise HTTPException(
                    status_code=409,
                    detail="This older arm motion must be retested and approved before pose or gesture playback.",
                )
            motion_type = workspace.get("motion_type") or (
                "pose" if len(workspace.get("keyframes", [])) == 1 else "gesture"
            )
            expected_type = "pose" if arm_command["method"] in {"pose", "pose_while"} else "gesture"
            if arm_command["method"] != "arm_motion" and motion_type != expected_type:
                raise HTTPException(
                    status_code=409,
                    detail=f"This approved arm motion is a {motion_type}, not a {expected_type}.",
                )
            gesture_repeats = (
                arm_command["method"] in _GESTURE_REPEAT_METHODS
                or (
                    arm_command["method"] == "gesture"
                    and arm_command.get("cycles", 1) > 1
                )
            )
            if gesture_repeats and (
                not isinstance(workspace.get("lifecycle"), dict)
                or not isinstance(workspace["lifecycle"].get("test_evidence"), dict)
                or workspace["lifecycle"]["test_evidence"].get("gesture_cycle_tested") is not True
            ):
                raise HTTPException(
                    status_code=409,
                    detail="This gesture must be physically retested with its repeating cycle before timed or concurrent playback.",
                )
            arm_workspaces[workspace_id] = workspace
    if safe_mode:
        if (
            isinstance(safe_mode_stop_margin_m, bool)
            or not isinstance(safe_mode_stop_margin_m, (int, float))
            or not math.isfinite(float(safe_mode_stop_margin_m))
            or not 0 < float(safe_mode_stop_margin_m) <= 5
        ):
            raise HTTPException(status_code=503, detail="Safe Mode stop margin is invalid.")
        _validate_safe_mode_commands(commands)
    if _client is None:
        raise HTTPException(status_code=409, detail="Connect the G1 SDK before running a robot program.")
    if not _run_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A robot program is already running.")

    if reset_stop_request:
        _stop_requested.clear()
    results: list[dict[str, Any]] = []
    command_events: list[dict[str, Any]] = []
    command_event_lock = threading.Lock()
    conditions_evaluated: list[dict[str, Any]] = []
    boolean_variables: dict[str, bool] = {}
    executed_count = 0
    execution_count_lock = threading.Lock()
    safety_interventions: list[dict[str, Any]] = []
    heading_feedback_warnings: list[str] = []
    pending_auto_release: dict[str, Any] | None = None
    locomotion_velocity = (0.0, 0.0, 0.0)
    try:
        def contains_locomotion(nodes: list[dict[str, Any]]) -> bool:
            for node in nodes:
                if node.get("method") in {
                    "walk", "backward", "slowwalk", "fastwalk",
                    "walktime", "backwardtime", "slowwalktime", "fastwalktime",
                    "sidestep", "turn", "turn_around_180",
                }:
                    return True
                if node.get("type") == "repeat" and contains_locomotion(node["body"]):
                    return True
                if node.get("type") == "condition" and (
                    contains_locomotion(node["then"]) or contains_locomotion(node["else"])
                ):
                    return True
                if node.get("type") == "concurrent" and any(
                    contains_locomotion(branch) for branch in node["branches"]
                ):
                    return True
            return False

        if prepare_locomotion and contains_locomotion(commands):
            _prepare_locomotion_ready()
        _log_event("program_started", command_count=len(commands), commands=commands)

        def finish_pending_auto_release() -> None:
            nonlocal pending_auto_release
            if pending_auto_release is None:
                return
            pending_auto_release["completed"].wait()
            pending_auto_release["timer"].join()
            error = pending_auto_release["error"]
            pending_auto_release = None
            if error is not None:
                raise HTTPException(
                    status_code=502,
                    detail=f"Could not return the held arm gesture to the down pose: {error}",
                ) from error

        def cancel_pending_auto_release() -> None:
            nonlocal pending_auto_release
            if pending_auto_release is None:
                return
            pending = pending_auto_release
            with pending["lock"]:
                pending["cancelled"] = True
                pending["timer"].cancel()
                pending["completed"].set()
            pending["timer"].join()
            pending_auto_release = None

        def release_pending_auto_release_now() -> None:
            nonlocal pending_auto_release
            if pending_auto_release is None:
                return
            pending = pending_auto_release
            with pending["lock"]:
                release_needed = not pending["completed"].is_set() or pending["error"] is not None
                pending["cancelled"] = True
                pending["timer"].cancel()
                pending["completed"].set()
            pending["timer"].join()
            pending_auto_release = None
            if not release_needed:
                return
            if _arm_client is None:
                raise HTTPException(
                    status_code=409,
                    detail="Arm SDK disconnected before the pending gesture could be released.",
                )
            _sdk_result(
                _arm_client.ExecuteAction(_ARM_ACTION_IDS["release arm"]),
                "ExecuteAction (release arm after command failure)",
            )
            _clear_legacy_arm_hold(pending["hold_token"])
            _log_event("arm_action_return_to_down", status="released_after_command_failure")

        def execute_arm_action(
            command: dict[str, Any],
            index: int,
            hold_seconds: float,
            return_to_down: bool = False,
        ) -> None:
            nonlocal pending_auto_release
            if _arm_client is None:
                raise HTTPException(status_code=409, detail="Connect the G1 arm-action SDK before running an arm preset.")
            if command["action"] == "release arm":
                cancel_pending_auto_release()
            elif pending_auto_release is not None:
                finish_pending_auto_release()
            _sdk_result(
                _arm_client.ExecuteAction(command["action_id"]),
                "ExecuteAction",
            )
            hold_token = None
            if command["action"] == "release arm":
                _clear_legacy_arm_hold()
            elif (
                command["action"] in _ARM_ACTIONS_THAT_MAY_HOLD
                or command["action"] in _ARM_HOLD_ACTION_IDS
                or command["method"] == "hold_arm"
            ):
                hold_token = uuid.uuid4().hex
                _set_legacy_arm_hold(hold_token, math.inf)
            _log_event(
                "arm_action_accepted",
                index=index,
                action=command["action"],
                action_id=command["action_id"],
                hold_seconds=hold_seconds,
                note="SDK acceptance does not confirm pose completion; the hold is a timed delay, not active joint control.",
            )
            action_runtime = (
                _legacy_arm_action_run_times()[command["action"]]
                if return_to_down
                else max(_ARM_ACTION_REQUEST_SPACING_SECONDS, hold_seconds)
            )
            if return_to_down:
                pending = {
                    "completed": threading.Event(),
                    "error": None,
                    "cancelled": False,
                    "lock": threading.Lock(),
                    "hold_token": hold_token,
                }

                def release_after_hold() -> None:
                    with pending["lock"]:
                        if pending["cancelled"]:
                            pending["completed"].set()
                            return
                        try:
                            _sdk_result(
                                _arm_client.ExecuteAction(_ARM_ACTION_IDS["release arm"]),
                                "ExecuteAction (release arm)",
                            )
                            _log_event(
                                "arm_action_return_to_down",
                                index=index,
                                action=command["action"],
                                release_action_id=_ARM_ACTION_IDS["release arm"],
                                note="The release preset was accepted; the SDK does not confirm pose completion.",
                            )
                            _clear_legacy_arm_hold(pending["hold_token"])
                        except Exception as error:
                            pending["error"] = error
                            _set_legacy_arm_hold(pending["hold_token"], math.inf)
                            _log_event(
                                "arm_action_return_to_down_failed",
                                index=index,
                                action=command["action"],
                                error=str(error),
                            )
                        finally:
                            pending["completed"].set()

                timer = threading.Timer(
                    action_runtime + _LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS,
                    release_after_hold,
                )
                timer.daemon = True
                pending["timer"] = timer
                pending_auto_release = pending
                _set_legacy_arm_hold(
                    hold_token,
                    time.monotonic() + action_runtime + _LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS,
                )
                timer.start()
            if _stop_requested.wait(action_runtime):
                raise HTTPException(
                    status_code=409,
                    detail="Stop requested after the arm preset was accepted. The SDK has no verified way to cancel the active arm motion.",
                )
            if return_to_down:
                return

        def execute_locomotion(
            vx: float,
            vy: float,
            vyaw: float,
            duration: float,
            *,
            continue_to_next: bool,
            heading_target_rad: float | None = None,
            turn_target_yaw_rad: float | None = None,
        ) -> dict[str, Any] | None:
            nonlocal locomotion_velocity
            def on_heading_feedback_warning(reason: str) -> None:
                if reason not in heading_feedback_warnings:
                    heading_feedback_warnings.append(reason)

            heading_reader = (
                _read_fresh_imu_yaw
                if heading_target_rad is not None or turn_target_yaw_rad is not None
                else None
            )
            if safe_mode:
                obstacle, locomotion_velocity = _move(
                    vx,
                    vy,
                    vyaw,
                    duration,
                    initial_velocity=locomotion_velocity,
                    continue_to_next=continue_to_next,
                    safe_mode=True,
                    safe_mode_stop_margin_m=float(safe_mode_stop_margin_m),
                    heading_target_rad=heading_target_rad,
                    turn_target_yaw_rad=turn_target_yaw_rad,
                    heading_reader=heading_reader,
                    on_heading_feedback_warning=on_heading_feedback_warning,
                )
                return obstacle
            obstacle, locomotion_velocity = _move(
                vx,
                vy,
                vyaw,
                duration,
                initial_velocity=locomotion_velocity,
                continue_to_next=continue_to_next,
                heading_target_rad=heading_target_rad,
                turn_target_yaw_rad=turn_target_yaw_rad,
                heading_reader=heading_reader,
                on_heading_feedback_warning=on_heading_feedback_warning,
            )
            return obstacle

        def execute_command(
            command: dict[str, Any],
            next_node: dict[str, Any] | None = None,
            *,
            arm_motion_prevalidated: bool = False,
            keep_low_state_active: bool = False,
            arm_hold_release_event: threading.Event | None = None,
            gesture_peer_finished_event: threading.Event | None = None,
        ) -> None:
            nonlocal executed_count
            method = command["method"]
            if safe_mode and method in {"arm_action", "hold_arm"}:
                blocked_reason = _safe_mode_arm_block_reason(float(safe_mode_stop_margin_m))
                if blocked_reason:
                    intervention = {
                        "command": method,
                        "status": "skipped",
                        "reason": blocked_reason,
                    }
                    safety_interventions.append(intervention)
                    _log_event("safe_mode_arm_skipped", **intervention)
                    results.append(intervention)
                    return
            with execution_count_lock:
                executed_count += 1
                index = executed_count
            command_started_at = datetime.now(timezone.utc)
            _log_event("command_started", index=index, command=command)
            try:
                current_target = _command_locomotion_velocity(command)
                next_target = _command_locomotion_velocity(next_node) if next_node else None
                continue_to_next = (
                    current_target is not None
                    and next_target is not None
                    and not any(
                        current * target < 0
                        for current, target in zip(current_target, next_target)
                    )
                )
                apply_startup_compensation = (
                    current_target is not None
                    and locomotion_velocity == (0.0, 0.0, 0.0)
                    and not continue_to_next
                )
                heading_target_rad = None
                turn_target_yaw_rad = None
                if (
                    method in {
                        "walk", "backward", "slowwalk", "fastwalk",
                        "walktime", "backwardtime", "slowwalktime", "fastwalktime",
                        "sidestep", "turn", "turn_around_180",
                    }
                    and heading_correction_mode == "imu_assisted"
                ):
                    starting_yaw_rad = _wait_for_fresh_imu_yaw()
                    if starting_yaw_rad is None:
                        reason = (
                            "Fresh IMU yaw was unavailable before movement; "
                            "using calibrated open-loop correction."
                        )
                        heading_feedback_warnings.append(reason)
                        _log_event("heading_feedback_fallback", reason=reason, command=command)
                    elif method in {"turn", "turn_around_180"}:
                        direction_sign = 1 if command["direction"] == "left" else -1
                        turn_target_yaw_rad = math.atan2(
                            math.sin(
                                starting_yaw_rad
                                + direction_sign * math.radians(command["degrees"])
                            ),
                            math.cos(
                                starting_yaw_rad
                                + direction_sign * math.radians(command["degrees"])
                            ),
                        )
                    else:
                        heading_target_rad = starting_yaw_rad
                if method in _APPROVED_ARM_MOTION_METHODS:
                    if not arm_motion_prevalidated:
                        _require_legacy_arm_released()
                        try:
                            _validate_arm_test_stationary_state(robot_low_state())
                        except G1ArmSdkError as error:
                            raise HTTPException(status_code=409, detail=str(error)) from error
                    global _arm_sdk_controller
                    if _arm_sdk_controller is None:
                        _arm_sdk_controller = create_unitree_g1_arm_sdk(_low_state_cache.snapshot)
                    result = execute_approved_arm_workspace(
                        arm_workspaces[command["workspace_id"]],
                        _arm_sdk_controller,
                        _stop_requested.is_set,
                        speed_rad_s=command.get("speed_rad_s"),
                        hold_seconds=command.get("hold_seconds"),
                        run_for_seconds=command.get("run_for_seconds"),
                        finish_after_seconds=command.get("finish_after_seconds"),
                        stop_when=(
                            gesture_peer_finished_event
                            if method == "gesture_while_stop"
                            else None
                        ),
                        finish_cycle_when=(
                            gesture_peer_finished_event
                            if method == "gesture_while_finish"
                            else None
                        ),
                        repeat_until_finished=method in {
                            "gesture_for", "gesture_for_finish",
                            "gesture_while_stop", "gesture_while_finish",
                        },
                        repeat_count=command.get("cycles") if method == "gesture" else None,
                        hold_until=arm_hold_release_event if method == "pose_while" else None,
                        return_to_default=method != "arm_motion",
                    )
                    results.append(result)
                elif method == "stand":
                    _sdk_result(_client.SetFsmId(500), "Start")
                elif method in _POSTURE_TRANSITION_FSM_IDS:
                    _sdk_result(
                        _client.SetFsmId(_POSTURE_TRANSITION_FSM_IDS[method]),
                        method,
                    )
                elif method == "wait":
                    if _stop_requested.wait(command["seconds"]):
                        raise HTTPException(status_code=409, detail="Robot program stopped by teacher.")
                elif method == "getfsm":
                    _sdk_result_if_available(_client.GetFsmId(), "GetFsmId", results, method)
                elif method == "getactions":
                    if _arm_client is None:
                        raise HTTPException(status_code=409, detail="Connect the G1 arm-action SDK before listing arm actions.")
                    _sdk_result_if_available(_arm_client.GetActionList(), "GetActionList", results, method)
                elif method == "arm_action":
                    execute_arm_action(
                        command,
                        index,
                        _ARM_ACTION_REQUEST_SPACING_SECONDS,
                        return_to_down=(
                            command["action"] in _ARM_ACTIONS_THAT_MAY_HOLD
                            and not (
                                next_node
                                and next_node.get("method") == "arm_action"
                                and next_node.get("action") == "release arm"
                            )
                        ),
                    )
                elif method == "hold_arm":
                    execute_arm_action(command, index, command["seconds"])
                elif method == "getvolume":
                    if _audio_client is None:
                        raise HTTPException(status_code=409, detail="Connect the G1 audio SDK before reading speaker volume.")
                    _sdk_result_if_available(_audio_client.GetVolume(), "GetVolume", results, method)
                elif method == "say":
                    if _audio_client is None:
                        raise HTTPException(status_code=409, detail="Connect the G1 audio SDK before using text-to-speech.")
                    _sdk_result(_audio_client.TtsMaker(command["text"], command["speaker"]), "TtsMaker")
                elif method == "setvolume":
                    if _audio_client is None:
                        raise HTTPException(status_code=409, detail="Connect the G1 audio SDK before setting speaker volume.")
                    _sdk_result(_audio_client.SetVolume(command["volume"]), "SetVolume")
                elif method == "led":
                    if _audio_client is None:
                        raise HTTPException(status_code=409, detail="Connect the G1 audio SDK before controlling the head LED.")
                    _sdk_result(
                        _audio_client.LedControl(command["red"], command["green"], command["blue"]),
                        "LedControl",
                    )
                elif method == "playstop":
                    if _audio_client is None:
                        raise HTTPException(status_code=409, detail="Connect the G1 audio SDK before stopping audio playback.")
                    _sdk_result(_audio_client.PlayStop(command["app_name"]), "PlayStop")
                elif method in {"turn", "turn_around_180"}:
                    if current_target is None:
                        raise RuntimeError(f"No locomotion velocity is defined for {method}.")
                    _require_locomotion_ready(
                        keep_low_state_active=(
                            keep_low_state_active or turn_target_yaw_rad is not None
                        )
                    )
                    execute_locomotion(
                        *current_target,
                        _estimated_duration(
                            command,
                            apply_startup_compensation=apply_startup_compensation,
                        ),
                        continue_to_next=continue_to_next,
                        turn_target_yaw_rad=turn_target_yaw_rad,
                    )
                elif method == "sidestep":
                    if current_target is None:
                        raise RuntimeError(f"No locomotion velocity is defined for {method}.")
                    _require_locomotion_ready(
                        keep_low_state_active=(
                            keep_low_state_active or heading_target_rad is not None
                        )
                    )
                    execute_locomotion(
                        *current_target,
                        _estimated_duration(
                            command,
                            apply_startup_compensation=apply_startup_compensation,
                        ),
                        continue_to_next=continue_to_next,
                        heading_target_rad=heading_target_rad,
                    )
                else:
                    if current_target is not None:
                        duration = (
                            command["seconds"]
                            if method.endswith("time")
                            else _estimated_duration(
                                command,
                                apply_startup_compensation=apply_startup_compensation,
                            )
                        )
                        _require_locomotion_ready(
                            keep_low_state_active=(
                                keep_low_state_active or heading_target_rad is not None
                            )
                        )
                        obstacle = execute_locomotion(
                            *current_target,
                            duration,
                            continue_to_next=continue_to_next,
                            heading_target_rad=heading_target_rad,
                        )
                        if obstacle:
                            intervention = {
                                "command": method,
                                "status": "stopped",
                                "reason": obstacle.get("reason") or (
                                    f"{obstacle['sector']} clearance {obstacle['distance_m']:.2f} m "
                                    f"reached the {obstacle['stop_margin_m']:.2f} m stop margin."
                                ),
                            }
                            safety_interventions.append(intervention)
                            results.append(intervention)
            except Exception as error:
                _log_event("command_failed", index=index, command=command, error=str(error))
                raise
            command_completed_at = datetime.now(timezone.utc)
            _log_event("command_completed", index=index, command=command)
            if include_command_events:
                event = {
                    "index": index,
                    "command": dict(command),
                    "started_at": command_started_at.isoformat(),
                    "completed_at": command_completed_at.isoformat(),
                }
                with command_event_lock:
                    command_events.append(event)

        def execute_concurrent(branches: list[list[dict[str, Any]]]) -> None:
            actions = [action for branch in branches for action in branch]
            arm_motion_action = next(
                (action for action in actions if action.get("method") in _APPROVED_ARM_MOTION_METHODS),
                None,
            )
            pose_hold_release_event = (
                threading.Event()
                if any(action.get("method") == "pose_while" for action in actions)
                else None
            )
            gesture_peer_finished_event = (
                threading.Event()
                if any(action.get("method") in {"gesture_while_stop", "gesture_while_finish"} for action in actions)
                else None
            )
            has_locomotion = any(
                action.get("method") in {
                    "walk", "backward", "slowwalk", "fastwalk",
                    "walktime", "backwardtime", "slowwalktime", "fastwalktime",
                    "sidestep", "turn", "turn_around_180",
                }
                for action in actions
            )
            if arm_motion_action is not None:
                _require_legacy_arm_released()
                try:
                    _validate_arm_test_stationary_state(robot_low_state())
                except G1ArmSdkError as error:
                    raise HTTPException(status_code=409, detail=str(error)) from error
                global _arm_sdk_controller
                if _arm_sdk_controller is None:
                    _arm_sdk_controller = create_unitree_g1_arm_sdk(_low_state_cache.snapshot)
            if has_locomotion:
                _require_locomotion_ready(keep_low_state_active=arm_motion_action is not None)

            start_barrier = threading.Barrier(len(branches) + 1)
            branch_errors: list[Exception] = []
            branch_error_lock = threading.Lock()

            def execute_branch(branch: list[dict[str, Any]]) -> None:
                try:
                    start_barrier.wait()
                    for index, action in enumerate(branch):
                        if _stop_requested.is_set():
                            raise HTTPException(
                                status_code=409,
                                detail="Robot program stopped by teacher.",
                            )
                        execute_command(
                            action,
                            branch[index + 1] if index + 1 < len(branch) else None,
                            arm_motion_prevalidated=arm_motion_action is not None,
                            keep_low_state_active=arm_motion_action is not None,
                            arm_hold_release_event=(
                                pose_hold_release_event
                                if action.get("method") == "pose_while"
                                else None
                            ),
                            gesture_peer_finished_event=(
                                gesture_peer_finished_event
                                if action.get("method") in {"gesture_while_stop", "gesture_while_finish"}
                                else None
                            ),
                        )
                except Exception as error:
                    with branch_error_lock:
                        branch_errors.append(error)
                    _stop_requested.set()
                finally:
                    if (
                        pose_hold_release_event is not None
                        and not any(action.get("method") == "pose_while" for action in branch)
                    ):
                        pose_hold_release_event.set()
                    if (
                        gesture_peer_finished_event is not None
                        and not any(
                            action.get("method") in {"gesture_while_stop", "gesture_while_finish"}
                            for action in branch
                        )
                    ):
                        gesture_peer_finished_event.set()

            workers = [
                threading.Thread(target=execute_branch, args=(branch,), daemon=True)
                for branch in branches
            ]
            for worker in workers:
                worker.start()
            start_barrier.wait()
            for worker in workers:
                worker.join()
            if branch_errors:
                raise branch_errors[0]

        def execute_nodes(nodes: list[dict[str, Any]]) -> None:
            for index, node in enumerate(nodes):
                if _stop_requested.is_set():
                    raise HTTPException(status_code=409, detail="Robot program stopped by teacher.")
                node_type = node.get("type")
                if node_type == "concurrent":
                    execute_concurrent(node["branches"])
                    continue
                if node_type is None:
                    execute_command(node, nodes[index + 1] if index + 1 < len(nodes) else None)
                    continue
                if node_type == "repeat":
                    for _ in range(node["times"]):
                        execute_nodes(node["body"])
                    continue
                if node_type == "boolean_assignment":
                    boolean_variables[node["name"]] = node["value"]
                    _log_event("boolean_variable_assigned", name=node["name"], value=node["value"])
                    continue
                if node.get("variable") is not None:
                    variable = node["variable"]
                    if variable not in boolean_variables:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Boolean variable {variable!r} was not assigned before use.",
                        )
                    selected_then = boolean_variables[variable]
                    decision = {
                        "variable": variable,
                        "value": selected_then,
                        "branch": "then" if selected_then else "else",
                    }
                    conditions_evaluated.append(decision)
                    _log_event("boolean_condition_evaluated", **decision)
                    execute_nodes(node["then"] if selected_then else node["else"])
                    continue
                try:
                    sensor = node["sensor"]
                    sample = (
                        get_front_distance_sample()
                        if sensor == "front_distance_m"
                        else get_rear_distance_sample()
                    )
                except DistanceSensorError as error:
                    _log_event("distance_condition_failed", sensor=node["sensor"], error=str(error), condition=node)
                    _stop_requested.set()
                    try:
                        _sdk_result(_client.StopMove(), "StopMove")
                    except Exception as stop_error:
                        _log_event("safety_stop_failed", reason=str(error), error=str(stop_error))
                        raise HTTPException(
                            status_code=502,
                            detail=f"Distance condition failed: {error}. The G1 stop request also failed: {stop_error}",
                        ) from stop_error
                    _log_event("safety_stop_requested", reason="invalid_or_stale_distance_sample")
                    raise HTTPException(
                        status_code=503,
                        detail=f"Distance condition aborted safely: {error}. G1 locomotion stop was requested.",
                    ) from error
                if _stop_requested.is_set():
                    raise HTTPException(status_code=409, detail="Robot program stopped by teacher.")

                try:
                    selected_then = _distance_condition_result(
                        sample,
                        node["operator"],
                        node["threshold"],
                    )
                except DistanceSensorError as error:
                    _log_event("distance_condition_failed", sensor=node["sensor"], error=str(error), condition=node)
                    _stop_requested.set()
                    try:
                        _sdk_result(_client.StopMove(), "StopMove")
                    except Exception as stop_error:
                        _log_event("safety_stop_failed", reason=str(error), error=str(stop_error))
                        raise HTTPException(
                            status_code=502,
                            detail=f"Distance condition failed: {error}. The G1 stop request also failed: {stop_error}",
                        ) from stop_error
                    _log_event("safety_stop_requested", reason="ambiguous_distance_condition")
                    raise HTTPException(
                        status_code=503,
                        detail=f"Distance condition aborted safely: {error}. G1 locomotion stop was requested.",
                    ) from error
                decision = {
                    "sensor": sensor,
                    "operator": node["operator"],
                    "threshold_m": node["threshold"],
                    "distance_m": sample["distance_m"],
                    "clear": bool(sample.get("clear")),
                    "max_range_m": sample.get("max_range_m", 40.0),
                    "age_ms": sample["age_ms"],
                    "branch": "then" if selected_then else "else",
                }
                conditions_evaluated.append(decision)
                _log_event("distance_condition_evaluated", **decision)
                execute_nodes(node["then"] if selected_then else node["else"])

        execute_nodes(commands)
        finish_pending_auto_release()
        _log_event("program_completed", command_count=executed_count)
        response = {
            "status": "completed",
            "commandsExecuted": executed_count,
            "results": results,
            "physicalMotionVerified": False,
        }
        if include_command_events:
            response["command_events"] = sorted(command_events, key=lambda event: event["index"])
        if conditions_evaluated:
            response["conditionsEvaluated"] = conditions_evaluated
        if safety_interventions:
            response["safetyInterventions"] = safety_interventions
        if heading_feedback_warnings:
            response["warnings"] = heading_feedback_warnings
        return response
    except HTTPException as error:
        try:
            release_pending_auto_release_now()
        except Exception as release_error:
            _log_event(
                "arm_action_return_to_down_failed",
                error=str(release_error),
                original_error=str(error.detail),
            )
            raise HTTPException(
                status_code=502,
                detail=f"{error.detail} Pending arm release also failed: {release_error}",
            ) from release_error
        _log_event("program_failed", error=str(error.detail))
        raise
    except Exception as error:
        try:
            release_pending_auto_release_now()
        except Exception as release_error:
            _log_event(
                "arm_action_return_to_down_failed",
                error=str(release_error),
                original_error=str(error),
            )
            raise HTTPException(
                status_code=502,
                detail=f"G1 command failed: {error}. Pending arm release also failed: {release_error}",
            ) from release_error
        _log_event("program_failed", error=str(error))
        raise HTTPException(status_code=502, detail=f"G1 command failed: {error}") from error
    finally:
        if clear_stop_request:
            _stop_requested.clear()
        _run_lock.release()


def clear_robot_stop_request() -> None:
    _stop_requested.clear()


def stop_robot() -> dict[str, Any]:
    _stop_requested.set()
    if _client is None:
        _log_event("stop_requested", status="not_connected")
        return {
            "status": "not_connected",
            "program_stop_requested": True,
            "locomotion_stop_requested": False,
            "physical_stop_verified": False,
        }
    try:
        _sdk_result(_client.StopMove(), "StopMove")
    except Exception as error:
        _log_event("stop_failed", error=str(error))
        raise HTTPException(status_code=502, detail=f"Failed to stop the G1: {error}") from error
    _log_event("stop_requested", status="stopping")
    return {
        "status": "stopping",
        "program_stop_requested": True,
        "locomotion_stop_requested": True,
        "physical_stop_verified": False,
    }


def _sdk_result_if_available(result: Any, operation: str, outputs: list[dict[str, Any]], command: str) -> None:
    if not isinstance(result, tuple) or len(result) != 2:
        raise RuntimeError(f"G1 SDK operation {operation} returned an invalid response.")
    code, value = result
    _sdk_result(code, operation)
    outputs.append({"command": command, "value": value})
