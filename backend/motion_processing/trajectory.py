from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
from typing import Any


CONTROL_PERIOD_SECONDS = 0.004
MAX_JOINT_SPEED_RAD_PER_SECOND = 30.0
DEFAULT_JOINT_SPEED_RAD_PER_SECOND = 3.0
DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED = 6.0
DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED = 20.0
_MAX_TRAJECTORY_BYTES = 32 * 1024 * 1024
_MAX_DURATION_SECONDS = 600.0


class MotionTrajectoryError(RuntimeError):
    pass


def _worker_path() -> Path:
    configured = os.environ.get("UNI_EDU_RUCKIG_WORKER")
    if configured:
        return Path(configured)
    return Path(__file__).with_name("arm_motion_ruckig")


def generate_arm_trajectory(
    start_positions_rad: list[float],
    target_positions_rad: list[float],
    *,
    max_velocity_rad_s: float = DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    max_acceleration_rad_s2: float = DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
    max_jerk_rad_s3: float = DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
    minimum_duration_seconds: float | None = None,
    sample_period_seconds: float = CONTROL_PERIOD_SECONDS,
) -> dict[str, Any]:
    if not isinstance(start_positions_rad, list) or not 1 <= len(start_positions_rad) <= 11:
        raise MotionTrajectoryError("A transition must contain 1 to 11 starting joint positions.")
    if not isinstance(target_positions_rad, list) or len(target_positions_rad) != len(start_positions_rad):
        raise MotionTrajectoryError("Starting and target joint position counts must match.")
    for label, values in (
        ("Starting", start_positions_rad),
        ("Target", target_positions_rad),
    ):
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value))
            for value in values
        ):
            raise MotionTrajectoryError(f"{label} joint positions must be finite numbers.")

    constraints = {
        "max_velocity_rad_s": (max_velocity_rad_s, 0.0, MAX_JOINT_SPEED_RAD_PER_SECOND),
        "max_acceleration_rad_s2": (max_acceleration_rad_s2, 0.0, 100.0),
        "max_jerk_rad_s3": (max_jerk_rad_s3, 0.0, 1000.0),
        "sample_period_seconds": (sample_period_seconds, 0.0, 1.0),
    }
    for name, (value, minimum, maximum) in constraints.items():
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or not minimum < float(value) <= maximum
        ):
            raise MotionTrajectoryError(f"{name} must be greater than zero and at most {maximum:g}.")
    if minimum_duration_seconds is not None and (
        isinstance(minimum_duration_seconds, bool)
        or not isinstance(minimum_duration_seconds, (int, float))
        or not math.isfinite(float(minimum_duration_seconds))
        or not 0.0 <= float(minimum_duration_seconds) <= _MAX_DURATION_SECONDS
    ):
        raise MotionTrajectoryError("minimum_duration_seconds must be from 0 to 600 seconds.")

    worker = _worker_path()
    if not worker.is_file():
        raise MotionTrajectoryError(
            "The onboard Ruckig trajectory worker is not installed. Run the Uni-EDU-Studio G1 installer to build it."
        )

    request = {
        "start_positions_rad": start_positions_rad,
        "target_positions_rad": target_positions_rad,
        **{name: value for name, (value, _, _) in constraints.items()},
    }
    if minimum_duration_seconds is not None and minimum_duration_seconds > 0:
        request["minimum_duration_seconds"] = minimum_duration_seconds

    try:
        completed = subprocess.run(
            [str(worker)],
            input=json.dumps(request, allow_nan=False),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise MotionTrajectoryError(f"Unable to run the onboard Ruckig worker: {error}") from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or "Ruckig returned an unspecified error."
        raise MotionTrajectoryError(f"Ruckig trajectory generation failed: {detail}")
    if len(completed.stdout.encode("utf-8")) > _MAX_TRAJECTORY_BYTES:
        raise MotionTrajectoryError("Generated trajectory exceeds the response size limit.")
    try:
        trajectory = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise MotionTrajectoryError("The Ruckig worker returned invalid trajectory data.") from error

    times = trajectory.get("time_seconds")
    positions = trajectory.get("positions_rad")
    peak_velocity = trajectory.get("peak_velocity_rad_s")
    peak_acceleration = trajectory.get("peak_acceleration_rad_s2")
    peak_jerk = trajectory.get("peak_jerk_rad_s3")
    if (
        not isinstance(times, list)
        or not times
        or not isinstance(positions, list)
        or len(times) != len(positions)
        or not isinstance(peak_velocity, list)
        or not isinstance(peak_acceleration, list)
        or not isinstance(peak_jerk, list)
        or any(len(values) != len(start_positions_rad) for values in (peak_velocity, peak_acceleration, peak_jerk))
    ):
        raise MotionTrajectoryError("The Ruckig worker returned an incomplete trajectory.")
    if any(
        not isinstance(sample, list)
        or len(sample) != len(start_positions_rad)
        or any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in sample)
        for sample in positions
    ):
        raise MotionTrajectoryError("The Ruckig worker returned malformed trajectory samples.")
    for values in (peak_velocity, peak_acceleration, peak_jerk):
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) for value in values):
            raise MotionTrajectoryError("The Ruckig worker returned invalid constraint measurements.")
    if any(not isinstance(time, (int, float)) or not math.isfinite(time) for time in times):
        raise MotionTrajectoryError("The Ruckig worker returned invalid sample times.")
    trajectory["sample_period_seconds"] = sample_period_seconds
    return trajectory
