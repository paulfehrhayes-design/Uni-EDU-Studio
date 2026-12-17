from __future__ import annotations

import math
import time
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Sequence

if __package__:
    from .motion_processing.trajectory import (
        DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
        DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
        DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        MotionTrajectoryError,
        generate_arm_trajectory,
    )
else:
    from motion_processing.trajectory import (
        DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
        DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
        DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        MotionTrajectoryError,
        generate_arm_trajectory,
    )


ARM_JOINT_NAMES = (
    "left_shoulder_pitch_joint",
    "left_shoulder_roll_joint",
    "left_shoulder_yaw_joint",
    "left_elbow_joint",
    "left_wrist_roll_joint",
    "right_shoulder_pitch_joint",
    "right_shoulder_roll_joint",
    "right_shoulder_yaw_joint",
    "right_elbow_joint",
    "right_wrist_roll_joint",
)
ARM_MOTOR_INDICES = (15, 16, 17, 18, 19, 22, 23, 24, 25, 26)
WAIST_YAW_MOTOR_INDEX = 12
WAIST_YAW_JOINT_NAME = "waist_yaw_joint"
WAIST_YAW_JOINT_LIMITS = (-2.618, 2.618)
WAIST_YAW_MAX_SPEED_RAD_PER_SECOND = 30.0
ARM_ENABLE_WEIGHT_INDEX = 29
ARM_JOINT_LIMITS = (
    (-3.0892, 2.6704),
    (-1.5882, 2.2515),
    (-2.618, 2.618),
    (-1.0472, 2.0944),
    (-1.972222054, 1.972222054),
    (-3.0892, 2.6704),
    (-2.2515, 1.5882),
    (-2.618, 2.618),
    (-1.0472, 2.0944),
    (-1.972222054, 1.972222054),
)

DEFAULT_ARM_POSE_RAD = (
    0.35, 0.18, 0.0, 0.87, 0.0,
    0.35, -0.18, 0.0, 0.87, 0.0,
)
ARM_COLLISION_CAPSULES = (
    ("shoulder_pitch_joint", (0.0, 0.0, 0.0), (0.0, 0.038, -0.013831), 0, "shoulder-connector"),
    ("shoulder_roll_joint", (0.0, 0.0, 0.0), (0.0, 0.0, -0.1032), 1, "upper-arm"),
    ("shoulder_yaw_joint", (0.0, 0.0, -0.08), (0.0, 0.0, 0.05), 2, "upper-arm"),
    ("elbow_joint", (-0.01, 0.0, -0.01), (0.08, 0.0, -0.01), 3, "forearm"),
    ("wrist_roll_joint", (0.02, 0.0, 0.0), (0.22, 0.0, 0.0), 4, "hand"),
)
ARM_COLLISION_BODY_CAPSULES = (
    ((0.0060365, 0.0, 0.124), (0.0060365, 0.0, 0.244), 0.09, True),
    ((-0.0039635, 0.0, 0.474), (-0.0039635, 0.0, 0.474), 0.06, True),
    ((0.0, 0.0, -0.08), (0.0, 0.0, -0.08), 0.07, False),
)
LOWER_BODY_COLLISION_CAPSULES = (
    ("hip_roll_link", (0.02, 0.0, 0.0), (0.02, 0.0, -0.08), 0.06),
    ("hip_yaw_link", (0.0, 0.0, -0.03), (-0.06, 0.0, -0.17), 0.055),
    ("knee_link", (0.01, 0.0, 0.0), (0.01, 0.0, -0.15), 0.045),
    ("knee_link", (0.01, 0.0, -0.2), (0.01, 0.0, -0.28), 0.03),
    ("ankle_roll_link", (0.1, -0.026, -0.025), (0.05, -0.026, -0.025), 0.01),
    ("ankle_roll_link", (-0.044, -0.018, -0.025), (0.123, -0.018, -0.025), 0.01),
    ("ankle_roll_link", (-0.052, -0.01, -0.025), (0.13, -0.01, -0.025), 0.01),
    ("ankle_roll_link", (-0.054, 0.0, -0.025), (0.132, 0.0, -0.025), 0.01),
    ("ankle_roll_link", (-0.052, 0.01, -0.025), (0.13, 0.01, -0.025), 0.01),
    ("ankle_roll_link", (-0.044, 0.018, -0.025), (0.123, 0.018, -0.025), 0.01),
    ("ankle_roll_link", (0.1, 0.026, -0.025), (0.05, 0.026, -0.025), 0.01),
)
WAIST_YAW_PIVOT = (-0.0039635, 0.0, 0.044)

# Match the G1-23 arm cadence and velocity limiter used by XR teleoperation.
CONTROL_PERIOD_SECONDS = 1 / 250
MAX_JOINT_SPEED_RAD_PER_SECOND = 30.0
DEFAULT_JOINT_SPEED_RAD_PER_SECOND = 3.0
ARM_KP = 60.0
ARM_KD = 1.5
RELEASE_DURATION_SECONDS = 1.0


class G1ArmSdkError(RuntimeError):
    pass


def validate_arm_target(target: Sequence[float]) -> tuple[float, ...]:
    if not isinstance(target, (list, tuple)) or len(target) != len(ARM_JOINT_NAMES):
        raise G1ArmSdkError(f"Arm target must contain exactly {len(ARM_JOINT_NAMES)} joint positions.")
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in target):
        raise G1ArmSdkError("Arm target positions must be numeric.")
    values = tuple(float(value) for value in target)
    for name, value, (minimum, maximum) in zip(ARM_JOINT_NAMES, values, ARM_JOINT_LIMITS):
        if not math.isfinite(value):
            raise G1ArmSdkError(f"Arm target for {name} must be finite.")
        if not minimum <= value <= maximum:
            raise G1ArmSdkError(
                f"Arm target for {name} must be between {minimum:g} and {maximum:g} radians."
            )
    return values


def validate_waist_yaw_target(target: float | None) -> float | None:
    if target is None:
        return None
    if (
        isinstance(target, bool)
        or not isinstance(target, (int, float))
        or not math.isfinite(float(target))
        or not WAIST_YAW_JOINT_LIMITS[0] <= float(target) <= WAIST_YAW_JOINT_LIMITS[1]
    ):
        raise G1ArmSdkError(
            f"Waist yaw must be between {WAIST_YAW_JOINT_LIMITS[0]:g} and "
            f"{WAIST_YAW_JOINT_LIMITS[1]:g} radians."
        )
    return float(target)


def _matrix_multiply(first: tuple, second: tuple) -> tuple:
    return tuple(
        tuple(sum(first[row][index] * second[index][column] for index in range(3)) for column in range(3))
        for row in range(3)
    )


def _rotate_vector(rotation: tuple, vector: tuple[float, float, float]) -> tuple[float, float, float]:
    return tuple(
        sum(rotation[row][column] * vector[column] for column in range(3))
        for row in range(3)
    )


def _euler_xyz_matrix(roll: float, pitch: float, yaw: float) -> tuple:
    cosine_roll, sine_roll = math.cos(roll), math.sin(roll)
    cosine_pitch, sine_pitch = math.cos(pitch), math.sin(pitch)
    cosine_yaw, sine_yaw = math.cos(yaw), math.sin(yaw)
    return (
        (
            cosine_yaw * cosine_pitch,
            cosine_yaw * sine_pitch * sine_roll - sine_yaw * cosine_roll,
            cosine_yaw * sine_pitch * cosine_roll + sine_yaw * sine_roll,
        ),
        (
            sine_yaw * cosine_pitch,
            sine_yaw * sine_pitch * sine_roll + cosine_yaw * cosine_roll,
            sine_yaw * sine_pitch * cosine_roll - cosine_yaw * sine_roll,
        ),
        (-sine_pitch, cosine_pitch * sine_roll, cosine_pitch * cosine_roll),
    )


def _axis_angle_matrix(axis: tuple[float, float, float], angle: float) -> tuple:
    length = math.sqrt(sum(component * component for component in axis))
    if length <= 1e-12:
        raise G1ArmSdkError("G1 arm model contains a zero-length revolute axis.")
    x, y, z = (component / length for component in axis)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    complement = 1 - cosine
    return (
        (cosine + x * x * complement, x * y * complement - z * sine, x * z * complement + y * sine),
        (y * x * complement + z * sine, cosine + y * y * complement, y * z * complement - x * sine),
        (z * x * complement - y * sine, z * y * complement + x * sine, cosine + z * z * complement),
    )


@lru_cache(maxsize=1)
def _load_joint_model() -> dict[str, dict]:
    urdf_path = Path(__file__).resolve().parents[1] / "g1_23dof.urdf.txt"
    if not urdf_path.is_file():
        raise G1ArmSdkError(f"G1 collision model is unavailable at {urdf_path}.")
    try:
        root = ET.parse(urdf_path).getroot()
    except (ET.ParseError, OSError) as error:
        raise G1ArmSdkError(f"G1 collision model could not be read: {error}") from error

    joints_by_child = {}
    for element in root.findall("joint"):
        parent = element.find("parent")
        child = element.find("child")
        if parent is None or child is None:
            continue
        origin = element.find("origin")
        axis = element.find("axis")
        origin_xyz = tuple(float(value) for value in (origin.get("xyz", "0 0 0").split() if origin is not None else (0, 0, 0)))
        origin_rpy = tuple(float(value) for value in (origin.get("rpy", "0 0 0").split() if origin is not None else (0, 0, 0)))
        axis_xyz = tuple(float(value) for value in (axis.get("xyz", "0 0 0").split() if axis is not None else (0, 0, 0)))
        joints_by_child[child.get("link")] = {
            "name": element.get("name", ""),
            "type": element.get("type", "fixed"),
            "parent": parent.get("link", ""),
            "origin_xyz": origin_xyz,
            "origin_rpy": origin_rpy,
            "axis_xyz": axis_xyz,
        }

    return joints_by_child


@lru_cache(maxsize=1)
def _load_arm_kinematic_chains() -> dict[str, tuple[dict, ...]]:
    joints_by_child = _load_joint_model()
    chains = {}
    for side in ("left", "right"):
        chain = []
        link = f"{side}_wrist_roll_rubber_hand"
        while link != "pelvis":
            joint = joints_by_child.get(link)
            if joint is None:
                raise G1ArmSdkError(f"G1 arm collision model has no parent joint for {link}.")
            chain.append(joint)
            link = joint["parent"]
        chains[side] = tuple(reversed(chain))
    return chains


@lru_cache(maxsize=1)
def _load_lower_body_collision_capsules() -> tuple[tuple, ...]:
    joints_by_child = _load_joint_model()
    capsules = []
    for side in ("left", "right"):
        for suffix, local_start, local_end, radius in LOWER_BODY_COLLISION_CAPSULES:
            link = f"{side}_{suffix}"
            chain = []
            while link != "pelvis":
                joint = joints_by_child.get(link)
                if joint is None:
                    raise G1ArmSdkError(f"G1 collision model has no parent joint for {link}.")
                chain.append(joint)
                link = joint["parent"]

            position = (0.0, 0.0, 0.0)
            rotation = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
            for joint in reversed(chain):
                translated = _rotate_vector(rotation, joint["origin_xyz"])
                position = tuple(position[index] + translated[index] for index in range(3))
                rotation = _matrix_multiply(rotation, _euler_xyz_matrix(*joint["origin_rpy"]))
            start_offset = _rotate_vector(rotation, local_start)
            end_offset = _rotate_vector(rotation, local_end)
            start = tuple(position[index] + start_offset[index] for index in range(3))
            end = tuple(position[index] + end_offset[index] for index in range(3))
            capsules.append((start, end, radius, False))
    return tuple(capsules)


def _arm_collision_segments(
    side: str,
    target: tuple[float, ...],
    waist_yaw_rad: float = 0.0,
) -> tuple[tuple, ...]:
    chain = _load_arm_kinematic_chains()[side]
    target_offset = 0 if side == "left" else 5
    joint_angles = {
        joint_name: target[target_offset + index]
        for index, joint_name in enumerate(ARM_JOINT_NAMES[target_offset:target_offset + 5])
    }
    joint_angles[WAIST_YAW_JOINT_NAME] = waist_yaw_rad
    position = (0.0, 0.0, 0.0)
    rotation = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    segments = []
    for joint in chain:
        translated = _rotate_vector(rotation, joint["origin_xyz"])
        position = tuple(position[index] + translated[index] for index in range(3))
        rotation = _matrix_multiply(rotation, _euler_xyz_matrix(*joint["origin_rpy"]))
        if joint["type"] != "revolute":
            continue
        joint_name = joint["name"]
        rotation = _matrix_multiply(
            rotation,
            _axis_angle_matrix(
                joint["axis_xyz"],
                joint_angles.get(joint_name, 0.0),
            ),
        )
        geometry = next((
            item for item in ARM_COLLISION_CAPSULES
            if joint_name == f"{side}_{item[0]}"
        ), None)
        if geometry is None:
            continue
        _, local_start, local_end, joint_offset, kind = geometry
        if kind == "hand":
            local_end = (0.22, -0.02 if side == "left" else 0.02, 0.0)
        elif joint_name == f"{side}_shoulder_pitch_joint":
            local_end = (0.0, 0.038 if side == "left" else -0.038, -0.013831)
        start_offset = _rotate_vector(rotation, local_start)
        end_offset = _rotate_vector(rotation, local_end)
        start = tuple(position[index] + start_offset[index] for index in range(3))
        end = tuple(position[index] + end_offset[index] for index in range(3))
        segments.append((
            start,
            end,
            0.035,
            (0 if side == "left" else 5) + joint_offset,
            kind,
        ))
    return tuple(segments)


def _segment_distance(start_a: tuple, end_a: tuple, start_b: tuple, end_b: tuple) -> float:
    direction_a = tuple(end_a[index] - start_a[index] for index in range(3))
    direction_b = tuple(end_b[index] - start_b[index] for index in range(3))
    between = tuple(start_a[index] - start_b[index] for index in range(3))
    length_a = sum(value * value for value in direction_a)
    length_b = sum(value * value for value in direction_b)
    cross = sum(direction_a[index] * direction_b[index] for index in range(3))
    dot_a = sum(direction_a[index] * between[index] for index in range(3))
    dot_b = sum(direction_b[index] * between[index] for index in range(3))
    denominator = length_a * length_b - cross * cross
    amount_a = 0.0
    amount_b = 0.0
    if length_a > 1e-12 and length_b > 1e-12:
        amount_a = min(1.0, max(0.0, (cross * dot_b - dot_a * length_b) / denominator)) if denominator > 1e-12 else 0.0
        amount_b = (cross * amount_a + dot_b) / length_b
        if amount_b < 0:
            amount_b = 0.0
            amount_a = min(1.0, max(0.0, -dot_a / length_a))
        elif amount_b > 1:
            amount_b = 1.0
            amount_a = min(1.0, max(0.0, (cross - dot_a) / length_a))
    elif length_a > 1e-12:
        amount_a = min(1.0, max(0.0, -dot_a / length_a))
    elif length_b > 1e-12:
        amount_b = min(1.0, max(0.0, dot_b / length_b))
    closest_a = tuple(start_a[index] + direction_a[index] * amount_a for index in range(3))
    closest_b = tuple(start_b[index] + direction_b[index] * amount_b for index in range(3))
    return math.sqrt(sum((closest_a[index] - closest_b[index]) ** 2 for index in range(3)))


def _arm_clears_body(segments: tuple[tuple, ...], waist_yaw_rad: float = 0.0) -> bool:
    cosine = math.cos(waist_yaw_rad)
    sine = math.sin(waist_yaw_rad)
    body_capsules = (*ARM_COLLISION_BODY_CAPSULES, *_load_lower_body_collision_capsules())

    def rotate_body_point(point: tuple[float, float, float]) -> tuple[float, float, float]:
        relative = tuple(point[index] - WAIST_YAW_PIVOT[index] for index in range(3))
        return (
            WAIST_YAW_PIVOT[0] + cosine * relative[0] - sine * relative[1],
            WAIST_YAW_PIVOT[1] + sine * relative[0] + cosine * relative[1],
            point[2],
        )

    for start, end, radius, _, kind in segments:
        for body_index, (body_start, body_end, body_radius, rotates_with_waist) in enumerate(body_capsules):
            if kind == "shoulder-connector" and body_index == 0:
                continue
            if rotates_with_waist:
                body_start = rotate_body_point(body_start)
                body_end = rotate_body_point(body_end)
            if _segment_distance(start, end, body_start, body_end) <= radius + body_radius:
                return False
    return True


def _arm_segments_clear(segments: tuple[tuple, ...]) -> bool:
    for first, (start_a, end_a, radius_a, _, kind_a) in enumerate(segments):
        for second, (start_b, end_b, radius_b, _, kind_b) in enumerate(segments[first + 1:], first + 1):
            a_is_upper_arm = kind_a in {"upper-arm", "shoulder-connector"}
            b_is_upper_arm = kind_b in {"upper-arm", "shoulder-connector"}
            if second == first + 1 or (a_is_upper_arm and b_is_upper_arm):
                continue
            if _segment_distance(start_a, end_a, start_b, end_b) <= radius_a + radius_b:
                return False
    return True


def is_arm_target_collision_free(target: Sequence[float], waist_yaw_rad: float | None = None) -> bool:
    checked_target = validate_arm_target(target)
    checked_waist_yaw = validate_waist_yaw_target(waist_yaw_rad) or 0.0
    arms = {
        side: _arm_collision_segments(side, checked_target, checked_waist_yaw)
        for side in ("left", "right")
    }
    if any(
        not _arm_clears_body(segments, checked_waist_yaw) or not _arm_segments_clear(segments)
        for segments in arms.values()
    ):
        return False
    # Rubber-hand contact is intentional in actions such as clapping.
    return not any(
        _segment_distance(start_left, end_left, start_right, end_right) <= radius_left + radius_right
        for start_left, end_left, radius_left, _, left_kind in arms["left"]
        for start_right, end_right, radius_right, _, right_kind in arms["right"]
        if not (left_kind == "hand" and right_kind == "hand")
    )


def validate_arm_target_collision_free(
    target: Sequence[float],
    waist_yaw_rad: float | None = None,
) -> tuple[float, ...]:
    checked_target = validate_arm_target(target)
    checked_waist_yaw = validate_waist_yaw_target(waist_yaw_rad)
    if not is_arm_target_collision_free(checked_target, checked_waist_yaw):
        raise G1ArmSdkError("Arm target would cause a robot self-collision.")
    return checked_target


def validate_arm_transition_collision_free(
    start: Sequence[float],
    end: Sequence[float],
    start_waist_yaw_rad: float | None = None,
    end_waist_yaw_rad: float | None = None,
) -> None:
    checked_start_waist = validate_waist_yaw_target(start_waist_yaw_rad)
    checked_end_waist = validate_waist_yaw_target(end_waist_yaw_rad)
    checked_start = validate_arm_target_collision_free(start, checked_start_waist)
    checked_end = validate_arm_target_collision_free(end, checked_end_waist)
    checked_start_waist = checked_start_waist or 0.0
    checked_end_waist = checked_end_waist or 0.0
    steps = max(
        1,
        math.ceil(max(
            max(abs(end_value - start_value) for start_value, end_value in zip(checked_start, checked_end)),
            abs(checked_end_waist - checked_start_waist),
        ) / 0.06),
    )
    for step in range(1, steps):
        amount = step / steps
        target = tuple(
            start_value + (end_value - start_value) * amount
            for start_value, end_value in zip(checked_start, checked_end)
        )
        waist_yaw_rad = checked_start_waist + (checked_end_waist - checked_start_waist) * amount
        if not is_arm_target_collision_free(target, waist_yaw_rad):
            raise G1ArmSdkError("Arm transition passes through a robot self-collision.")


class G1ArmSdkController:
    def __init__(
        self,
        state_provider: Callable[[], dict[str, Any]],
        publisher: Any,
        message_factory: Callable[[], Any],
        crc: Any,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        control_period: float = CONTROL_PERIOD_SECONDS,
        max_joint_speed: float = MAX_JOINT_SPEED_RAD_PER_SECOND,
    ) -> None:
        self._state_provider = state_provider
        self._publisher = publisher
        self._message_factory = message_factory
        self._crc = crc
        self._monotonic = monotonic
        self._sleep = sleep
        self._control_period = control_period
        self._max_joint_speed = max_joint_speed
        self._active = False
        self._last_target: tuple[float, ...] | None = None
        self._last_waist_yaw_target: float | None = None

    def _measured_arm_positions(self) -> tuple[float, ...]:
        state = self._state_provider()
        if state.get("status") != "available":
            raise G1ArmSdkError(state.get("reason", "Fresh G1 LowState is unavailable."))
        age_ms = state.get("age_ms")
        if (
            isinstance(age_ms, bool)
            or not isinstance(age_ms, (int, float))
            or not math.isfinite(age_ms)
            or not 0 <= age_ms <= 250
        ):
            raise G1ArmSdkError("Fresh G1 LowState is required before commanding arm targets.")
        motors = state.get("motor_state")
        if not isinstance(motors, list) or len(motors) <= max(ARM_MOTOR_INDICES):
            raise G1ArmSdkError("G1 LowState does not contain all ten supported arm motors.")
        positions = []
        for index in ARM_MOTOR_INDICES:
            try:
                position = float(motors[index]["q"])
            except (KeyError, TypeError, ValueError) as error:
                raise G1ArmSdkError(f"G1 LowState motor {index} has no valid position.") from error
            if not math.isfinite(position):
                raise G1ArmSdkError(f"G1 LowState motor {index} has a non-finite position.")
            positions.append(position)
        return tuple(positions)

    def measured_arm_positions(self) -> tuple[float, ...]:
        return self._measured_arm_positions()

    def measured_waist_yaw(self) -> float:
        state = self._state_provider()
        if state.get("status") != "available":
            raise G1ArmSdkError(state.get("reason", "Fresh G1 LowState is unavailable."))
        age_ms = state.get("age_ms")
        if (
            isinstance(age_ms, bool)
            or not isinstance(age_ms, (int, float))
            or not math.isfinite(age_ms)
            or not 0 <= age_ms <= 250
        ):
            raise G1ArmSdkError("Fresh G1 LowState is required before commanding waist yaw.")
        motors = state.get("motor_state")
        if not isinstance(motors, list) or len(motors) <= WAIST_YAW_MOTOR_INDEX:
            raise G1ArmSdkError("G1 LowState does not contain the waist yaw motor.")
        try:
            position = float(motors[WAIST_YAW_MOTOR_INDEX]["q"])
        except (KeyError, TypeError, ValueError) as error:
            raise G1ArmSdkError("G1 LowState waist yaw position is invalid.") from error
        if not math.isfinite(position):
            raise G1ArmSdkError("G1 LowState waist yaw position is non-finite.")
        return position

    def _publish(
        self,
        positions: Sequence[float],
        enable_weight: float,
        waist_yaw_rad: float | None = None,
    ) -> None:
        message = self._message_factory()
        for index, position in zip(ARM_MOTOR_INDICES, positions):
            motor = message.motor_cmd[index]
            motor.q = float(position)
            motor.dq = 0.0
            motor.tau = 0.0
            motor.kp = ARM_KP
            motor.kd = ARM_KD
        checked_waist_yaw = validate_waist_yaw_target(waist_yaw_rad)
        if checked_waist_yaw is not None:
            motor = message.motor_cmd[WAIST_YAW_MOTOR_INDEX]
            motor.q = checked_waist_yaw
            motor.dq = 0.0
            motor.tau = 0.0
            motor.kp = ARM_KP
            motor.kd = ARM_KD
        message.motor_cmd[ARM_ENABLE_WEIGHT_INDEX].q = float(enable_weight)
        message.crc = self._crc.Crc(message)
        if self._publisher.Write(message, timeout=1.0) is False:
            raise G1ArmSdkError("Unitree rt/arm_sdk did not accept the arm command.")
        self._last_target = tuple(float(position) for position in positions)
        self._last_waist_yaw_target = checked_waist_yaw
        self._active = enable_weight > 0.0

    def move_to(
        self,
        target: Sequence[float],
        stop_requested: Callable[[], bool] = lambda: False,
        duration_seconds: float | None = None,
        profile: str = "smoothstep",
        on_tick: Callable[[Sequence[float]], None] | None = None,
        waist_yaw_rad: float | None = None,
        max_velocity_rad_s: float = DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        max_acceleration_rad_s2: float = DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
        max_jerk_rad_s3: float = DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
    ) -> float:
        checked_target = validate_arm_target(target)
        checked_waist_yaw = validate_waist_yaw_target(waist_yaw_rad)
        if not isinstance(profile, str) or profile not in {"smoothstep", "recorded_linear", "ruckig"}:
            raise G1ArmSdkError("Arm trajectory profile is unsupported.")
        measured = self._measured_arm_positions()
        measured_waist_yaw = self.measured_waist_yaw() if checked_waist_yaw is not None else None
        if stop_requested():
            raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
        if profile == "ruckig":
            start_positions = list(measured)
            target_positions = list(checked_target)
            if checked_waist_yaw is not None and measured_waist_yaw is not None:
                start_positions.append(measured_waist_yaw)
                target_positions.append(checked_waist_yaw)
            try:
                trajectory = generate_arm_trajectory(
                    start_positions,
                    target_positions,
                    max_velocity_rad_s=min(float(max_velocity_rad_s), self._max_joint_speed),
                    max_acceleration_rad_s2=max_acceleration_rad_s2,
                    max_jerk_rad_s3=max_jerk_rad_s3,
                    minimum_duration_seconds=max(
                        self._control_period,
                        float(duration_seconds or 0.0),
                    ),
                    sample_period_seconds=self._control_period,
                )
                previous_arm = tuple(measured)
                previous_waist = measured_waist_yaw
                for sample in trajectory["positions_rad"]:
                    sample_arm = validate_arm_target_collision_free(sample[:10], sample[10] if len(sample) == 11 else None)
                    sample_waist = sample[10] if len(sample) == 11 else None
                    validate_arm_transition_collision_free(
                        previous_arm,
                        sample_arm,
                        previous_waist,
                        sample_waist,
                    )
                    previous_arm = sample_arm
                    previous_waist = sample_waist
                if (
                    max(trajectory["peak_velocity_rad_s"], default=0.0) > max_velocity_rad_s + 0.01
                    or max(trajectory["peak_acceleration_rad_s2"], default=0.0) > max_acceleration_rad_s2 + 0.05
                    or max(trajectory["peak_jerk_rad_s3"], default=0.0) > max_jerk_rad_s3 + 0.5
                ):
                    raise G1ArmSdkError("Generated Ruckig trajectory exceeds a configured motion limit.")
            except (MotionTrajectoryError, ValueError) as error:
                raise G1ArmSdkError(str(error)) from error
            samples = trajectory["positions_rad"][1:]
            self._publish(measured, 1.0, measured_waist_yaw)
            next_tick = self._monotonic()
            for sample in samples:
                next_tick += self._control_period
                self._sleep(max(0.0, next_tick - self._monotonic()))
                if stop_requested():
                    raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
                self._measured_arm_positions()
                positions = sample[:10]
                sample_waist = sample[10] if len(sample) == 11 else None
                self._publish(positions, 1.0, sample_waist)
                if on_tick:
                    on_tick(positions)
            return len(samples) * self._control_period
        peak_speed_multiplier = 1.5 if profile == "smoothstep" else 1.0
        minimum_arm_duration = (
            max(abs(end - start) for start, end in zip(measured, checked_target))
            * peak_speed_multiplier
            / self._max_joint_speed
        )
        minimum_waist_duration = (
            abs(checked_waist_yaw - measured_waist_yaw)
            * peak_speed_multiplier
            / WAIST_YAW_MAX_SPEED_RAD_PER_SECOND
            if checked_waist_yaw is not None and measured_waist_yaw is not None
            else 0.0
        )
        minimum_duration = max(
            self._control_period,
            minimum_arm_duration,
            minimum_waist_duration,
        )
        if duration_seconds is not None and (
            isinstance(duration_seconds, bool)
            or not isinstance(duration_seconds, (int, float))
            or not math.isfinite(float(duration_seconds))
            or float(duration_seconds) + 1e-9 < minimum_duration
        ):
            raise G1ArmSdkError(
                f"Arm transition needs at least {minimum_duration:.2f} seconds at the supported joint speed."
            )
        duration = max(minimum_duration, float(duration_seconds or minimum_duration))
        self._publish(measured, 1.0, measured_waist_yaw)
        steps = max(1, math.ceil(duration / self._control_period))
        next_tick = self._monotonic()
        for step in range(1, steps + 1):
            next_tick += self._control_period
            self._sleep(max(0.0, next_tick - self._monotonic()))
            if stop_requested():
                raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
            self._measured_arm_positions()
            progress = step / steps
            ratio = progress if profile == "recorded_linear" else progress * progress * (3 - 2 * progress)
            positions = tuple(
                start + (end - start) * ratio
                for start, end in zip(measured, checked_target)
            )
            waist_position = (
                measured_waist_yaw + (checked_waist_yaw - measured_waist_yaw) * ratio
                if checked_waist_yaw is not None and measured_waist_yaw is not None
                else None
            )
            self._publish(positions, 1.0, waist_position)
            if on_tick:
                on_tick(positions)
        return steps * self._control_period

    def hold(
        self,
        target: Sequence[float],
        duration: float,
        stop_requested: Callable[[], bool] = lambda: False,
        on_tick: Callable[[], None] | None = None,
        waist_yaw_rad: float | None = None,
    ) -> None:
        checked_target = validate_arm_target(target)
        checked_waist_yaw = validate_waist_yaw_target(waist_yaw_rad)
        if not math.isfinite(duration) or duration <= 0:
            raise G1ArmSdkError("Arm hold duration must be a positive finite number of seconds.")
        steps = max(1, math.ceil(duration / self._control_period))
        next_tick = self._monotonic()
        for step in range(steps):
            if stop_requested():
                raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
            self._measured_arm_positions()
            if checked_waist_yaw is not None:
                self.measured_waist_yaw()
            self._publish(checked_target, 1.0, checked_waist_yaw)
            if on_tick is not None:
                on_tick()
            next_tick += self._control_period
            if step + 1 < steps:
                self._sleep(max(0.0, next_tick - self._monotonic()))

    def release(self) -> None:
        if not self._active or self._last_target is None:
            return
        positions = self._measured_arm_positions()
        waist_yaw_rad = (
            self.measured_waist_yaw()
            if self._last_waist_yaw_target is not None
            else None
        )
        steps = max(1, math.ceil(RELEASE_DURATION_SECONDS / self._control_period))
        for step in range(1, steps + 1):
            ratio = step / steps
            self._publish(positions, 1.0 - ratio, waist_yaw_rad)
            if step < steps:
                self._sleep(self._control_period)


def create_unitree_g1_arm_sdk(state_provider: Callable[[], dict[str, Any]]) -> G1ArmSdkController:
    try:
        from unitree_sdk2py.core.channel import ChannelPublisher
        from unitree_sdk2py.idl.default import unitree_hg_msg_dds__LowCmd_
        from unitree_sdk2py.idl.unitree_hg.msg.dds_ import LowCmd_
        from unitree_sdk2py.utils.crc import CRC
    except ImportError as error:
        raise G1ArmSdkError(
            "Unitree SDK2 Python does not provide the G1 Arm SDK message types."
        ) from error

    publisher = ChannelPublisher("rt/arm_sdk", LowCmd_)
    result = publisher.Init()
    if result not in (None, 0):
        raise G1ArmSdkError(f"Could not initialize Unitree rt/arm_sdk publisher (code {result}).")
    return G1ArmSdkController(
        state_provider,
        publisher,
        unitree_hg_msg_dds__LowCmd_,
        CRC(),
    )
