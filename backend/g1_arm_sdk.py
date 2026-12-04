from __future__ import annotations

import math
import time
from typing import Any, Callable, Sequence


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

ARM_SAFE_ELBOW_RANGE = (0.25, 1.6)
DEFAULT_ARM_POSE_RAD = (
    0.35, 0.18, 0.0, 0.87, 0.0,
    0.35, -0.18, 0.0, 0.87, 0.0,
)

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
    for elbow_index in (3, 8):
        elbow_value = values[elbow_index]
        if not ARM_SAFE_ELBOW_RANGE[0] <= elbow_value <= ARM_SAFE_ELBOW_RANGE[1]:
            raise G1ArmSdkError(
                f"Arm target for {ARM_JOINT_NAMES[elbow_index]} must remain between "
                f"{ARM_SAFE_ELBOW_RANGE[0]:g} and {ARM_SAFE_ELBOW_RANGE[1]:g} radians "
                "to avoid robot self-collision."
            )
    return values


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

    def _publish(self, positions: Sequence[float], enable_weight: float) -> None:
        message = self._message_factory()
        for index, position in zip(ARM_MOTOR_INDICES, positions):
            motor = message.motor_cmd[index]
            motor.q = float(position)
            motor.dq = 0.0
            motor.tau = 0.0
            motor.kp = ARM_KP
            motor.kd = ARM_KD
        message.motor_cmd[ARM_ENABLE_WEIGHT_INDEX].q = float(enable_weight)
        message.crc = self._crc.Crc(message)
        if self._publisher.Write(message, timeout=1.0) is False:
            raise G1ArmSdkError("Unitree rt/arm_sdk did not accept the arm command.")
        self._last_target = tuple(float(position) for position in positions)
        self._active = enable_weight > 0.0

    def move_to(
        self,
        target: Sequence[float],
        stop_requested: Callable[[], bool] = lambda: False,
        duration_seconds: float | None = None,
    ) -> float:
        checked_target = validate_arm_target(target)
        measured = self._measured_arm_positions()
        if stop_requested():
            raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
        minimum_duration = max(
            self._control_period,
            max(abs(end - start) for start, end in zip(measured, checked_target))
            / self._max_joint_speed,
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
        self._publish(measured, 1.0)
        steps = max(1, math.ceil(duration / self._control_period))
        next_tick = self._monotonic()
        for step in range(1, steps + 1):
            if stop_requested():
                raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
            self._measured_arm_positions()
            ratio = step / steps
            positions = tuple(
                start + (end - start) * ratio
                for start, end in zip(measured, checked_target)
            )
            self._publish(positions, 1.0)
            next_tick += self._control_period
            if step < steps:
                self._sleep(max(0.0, next_tick - self._monotonic()))
        return duration

    def hold(
        self,
        target: Sequence[float],
        duration: float,
        stop_requested: Callable[[], bool] = lambda: False,
        on_tick: Callable[[], None] | None = None,
    ) -> None:
        checked_target = validate_arm_target(target)
        if not math.isfinite(duration) or duration <= 0:
            raise G1ArmSdkError("Arm hold duration must be a positive finite number of seconds.")
        steps = max(1, math.ceil(duration / self._control_period))
        next_tick = self._monotonic()
        for step in range(steps):
            if stop_requested():
                raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
            self._measured_arm_positions()
            self._publish(checked_target, 1.0)
            if on_tick is not None:
                on_tick()
            next_tick += self._control_period
            if step + 1 < steps:
                self._sleep(max(0.0, next_tick - self._monotonic()))

    def release(self) -> None:
        if not self._active or self._last_target is None:
            return
        positions = self._measured_arm_positions()
        steps = max(1, math.ceil(RELEASE_DURATION_SECONDS / self._control_period))
        for step in range(1, steps + 1):
            ratio = step / steps
            self._publish(positions, 1.0 - ratio)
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
