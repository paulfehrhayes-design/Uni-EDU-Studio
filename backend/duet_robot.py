from __future__ import annotations

import ast
import fcntl
import hashlib
import json
import math
import os
import socket
import threading
import time
import uuid
from pathlib import Path

try:
    from .lidar_distance import (
        DistanceSensorError,
        get_front_distance_sample,
        get_rear_distance_sample,
    )
    from .safe_mode import (
        SAFE_MODE_STOP_MARGIN_METERS,
        current_navigation_safety_snapshot,
        obstacle_within_margin,
        registered_arm_obstacle,
        registered_base_obstacle,
    )
    from .velocity_slew import VelocitySlewLimits, configured_velocity_slew_limits, slew_velocity
except ImportError:
    from lidar_distance import (
        DistanceSensorError,
        get_front_distance_sample,
        get_rear_distance_sample,
    )
    from safe_mode import (
        SAFE_MODE_STOP_MARGIN_METERS,
        current_navigation_safety_snapshot,
        obstacle_within_margin,
        registered_arm_obstacle,
        registered_base_obstacle,
    )
    from velocity_slew import VelocitySlewLimits, configured_velocity_slew_limits, slew_velocity

DUET_ROBOT_MODEL = "g1_23dof"
DUET_PROTOCOL = "uni-edu-duet-v1"
DUET_BASE_CAPABILITIES = {"base_velocity", "wait", "stop"}
DUET_ALLOWED_CAPABILITIES = DUET_BASE_CAPABILITIES | {
    "arm_pose",
    "arm_targets",
    "arm_feedback",
    "gateway_identity",
    "fsm_control",
}
DUET_FSM_STATES = {
    "passive": 1,
    "fixstand": 2,
    "velocity": 3,
    "handoff": 4,
}
DUET_FSM_TRANSITIONS = {
    "passive": {2, 3, 4},
    "fixstand": {1, 3, 4},
    "velocity": {2},
}
DUET_MOVEMENT_PRESETS = {
    "walk": (0.15, 0.0, 0.0),
    # Backwards compatibility for saved DUET programs authored before the
    # Legacy-aligned `walk` spelling was introduced.
    "forward": (0.15, 0.0, 0.0),
    "backward": (-0.1, 0.0, 0.0),
    "strafe_left": (0.0, 0.1, 0.0),
    "strafe_right": (0.0, -0.1, 0.0),
    "turn_left": (0.0, 0.0, 0.25),
    "turn_right": (0.0, 0.0, -0.25),
    "arc_forward_left": (0.12, 0.0, 0.2),
    "arc_forward_right": (0.12, 0.0, -0.2),
    "arc_backward_left": (-0.08, 0.0, 0.2),
    "arc_backward_right": (-0.08, 0.0, -0.2),
}
DUET_ARM_CATALOG_PATH = Path(__file__).resolve().parent.parent / "src" / "sim" / "duetArmCatalog.json"
with DUET_ARM_CATALOG_PATH.open(encoding="utf-8") as _catalog_file:
    DUET_ARM_CATALOG = json.load(_catalog_file)

_ARM_DEFAULT = DUET_ARM_CATALOG["defaultArm"]
_ARM_WORKSPACE = (
    (-2.0, 1.0), (-0.25, 1.6), (-1.0, 1.0), (-0.5, 1.6), (-1.5, 1.5),
    (-2.0, 1.0), (-1.6, 0.25), (-1.0, 1.0), (-0.5, 1.6), (-1.5, 1.5),
)


def _mirror_arm_target(target: list[float]) -> list[float]:
    return [target[0], -target[1], -target[2], target[3], -target[4]]


def _resolve_arm_pose_target(pose_name: str) -> list[float]:
    definition = DUET_ARM_CATALOG["poses"].get(pose_name)
    if definition is None and pose_name.startswith("right_"):
        definition = DUET_ARM_CATALOG["poses"].get(pose_name.replace("right_", "left_", 1))
    if definition is None:
        raise DuetProgramValidationError(f"Unsupported DUET arm pose '{pose_name}'.")

    if "left" in definition and "right" in definition:
        target = [*definition["left"], *definition["right"]]
    else:
        side = definition.get("side", "right" if pose_name.startswith("right_") else "left")
        arm_target = definition["target"]
        left = _ARM_DEFAULT.copy()
        right = _mirror_arm_target(_ARM_DEFAULT)
        if pose_name.startswith("right_") and definition.get("side") == "left":
            right = _mirror_arm_target(arm_target)
        elif side == "left":
            left = arm_target
        else:
            right = arm_target
        target = [*left, *right]

    if len(target) != 10 or any(
        not math.isfinite(value) or value < _ARM_WORKSPACE[index][0] or value > _ARM_WORKSPACE[index][1]
        for index, value in enumerate(target)
    ):
        raise DuetProgramValidationError(f"DUET arm pose '{pose_name}' exceeds the approved joint workspace.")
    return [float(value) for value in target]


DUET_ARM_POSE_TARGETS = {
    pose_name: _resolve_arm_pose_target(pose_name)
    for pose_name in DUET_ARM_CATALOG["poses"]
}
for _pose_name in tuple(DUET_ARM_POSE_TARGETS):
    if _pose_name.startswith("left_"):
        _right_name = _pose_name.replace("left_", "right_", 1)
        DUET_ARM_POSE_TARGETS.setdefault(_right_name, _resolve_arm_pose_target(_right_name))
DUET_ARM_POSES = set(DUET_ARM_POSE_TARGETS)
DUET_ARM_LEVELS = {"low", "mid", "high"}
DUET_ARM_MOTIONS = {
    "reach_and_return": ("forward", "carry"),
    "receive_and_hold": ("forward", "box_hold"),
    "hold_and_return": ("box_hold", "carry"),
    "receive_hold_return": ("forward", "box_hold", "carry"),
    "wave_left": {
        "low": ("left_wave_low", "left_wave_low_out", "left_wave_low", "left_wave_low_out", "carry"),
        "mid": ("left_wave_mid", "left_wave_mid_out", "left_wave_mid", "left_wave_mid_out", "carry"),
        "high": ("left_wave_high", "left_wave_high_out", "left_wave_high", "left_wave_high_out", "carry"),
    },
    "wave_right": {
        "low": ("right_wave_low", "right_wave_low_out", "right_wave_low", "right_wave_low_out", "carry"),
        "mid": ("right_wave_mid", "right_wave_mid_out", "right_wave_mid", "right_wave_mid_out", "carry"),
        "high": ("right_wave_high", "right_wave_high_out", "right_wave_high", "right_wave_high_out", "carry"),
    },
    "raise_left_arm": {
        "low": ("left_raise_low", "carry"),
        "mid": ("left_raise_mid", "carry"),
        "high": ("left_raise_high", "carry"),
    },
    "raise_right_arm": {
        "low": ("right_raise_low", "carry"),
        "mid": ("right_raise_mid", "carry"),
        "high": ("right_raise_high", "carry"),
    },
    "raise_both_arms": {
        "low": ("both_raise_low", "carry"),
        "mid": ("both_raise_mid", "carry"),
        "high": ("both_raise_high", "carry"),
    },
}
DUET_ARM_COMMANDS = {
    "arm_carry": ("carry",),
    "arm_reach": ("forward",),
    "arm_box_hold": ("box_hold",),
    "reach_and_return": DUET_ARM_MOTIONS["reach_and_return"],
    "receive_and_hold": DUET_ARM_MOTIONS["receive_and_hold"],
    "hold_and_return": DUET_ARM_MOTIONS["hold_and_return"],
    "receive_hold_return": DUET_ARM_MOTIONS["receive_hold_return"],
    **{
        f"{method}_{level}": poses
        for method, levels in DUET_ARM_MOTIONS.items()
        if isinstance(levels, dict)
        for level, poses in levels.items()
    },
}
DUET_ARM_GESTURES = {
    f"gesture_{name[len('legacy_'):] if name.startswith('legacy_') else name}": tuple(
        {"pose": pose, "target": _resolve_arm_pose_target(pose)}
        for pose in definition["poses"]
    )
    for name, definition in DUET_ARM_CATALOG["gestures"].items()
}
MAX_EXPANDED_COMMANDS = 400
COMMAND_LEASE_MS = 250
COMMAND_REFRESH_SECONDS = 0.1

_run_lock = threading.Lock()
_run_state_lock = threading.Lock()
_navigation_command_lock = threading.Lock()
_navigation_base_velocity = (0.0, 0.0, 0.0)
_navigation_velocity_updated_at: float | None = None
_stop_requested = threading.Event()
_commissioning_lock = threading.RLock()
_commissioning_state: dict | None = None


class DuetControllerError(RuntimeError):
    pass


class DuetProgramValidationError(DuetControllerError):
    pass


def _validate_safe_mode_movement(movement: dict) -> None:
    if not all(
        math.isfinite(float(movement[key]))
        for key in ("vx_mps", "vy_mps", "yaw_rate_rps", "duration_s")
    ):
        raise DuetProgramValidationError("Safe Mode movement contains an invalid swept-path parameter.")


def _validate_safe_mode_commands(commands: list[dict]) -> None:
    for command in commands:
        command_type = command.get("type")
        if command_type == "distance_condition":
            _validate_safe_mode_commands(command["then"])
            _validate_safe_mode_commands(command["else"])
        elif command_type == "concurrent":
            _validate_safe_mode_movement(command["movement"])
        elif command_type == "move":
            _validate_safe_mode_movement(command)
        elif command_type == "move_and_arm":
            _validate_safe_mode_movement(command)


def _safe_mode_arm_commands(command: dict) -> list[dict]:
    command_type = command.get("type")
    if command_type == "concurrent":
        return command.get("arm_commands", [])
    if command_type in {"arm_trajectory"}:
        return command.get("arm_commands", [])
    if command_type in {"arm_pose", "arm_target", "arm_target_hold", "reset_arms"}:
        return [command]
    if command_type == "move_and_arm":
        return [{"type": "arm_target", "pose": command["pose"]}]
    return []


def _gateway_configuration() -> tuple[Path, Path]:
    configured = os.getenv("DUET_CONTROL_DIR", "").strip()
    control_dir = Path(configured).expanduser() if configured else Path.home() / ".cache" / "uni-edu-duet"
    if not control_dir.is_absolute():
        raise DuetControllerError("DUET_CONTROL_DIR must be an absolute local directory path.")
    return control_dir / "controller.sock", control_dir / "controller.lock"


def _commissioning_report_path() -> Path:
    socket_path, _ = _gateway_configuration()
    return socket_path.parent / "commissioning_report.json"


def _commissioning_log_path() -> Path:
    socket_path, _ = _gateway_configuration()
    return socket_path.parent / "commissioning.jsonl"


def _catalog_digest() -> str:
    return hashlib.sha256(DUET_ARM_CATALOG_PATH.read_bytes()).hexdigest()


def _backend_digest() -> str:
    source_files = (Path(__file__), Path(__file__).with_name("server.py"))
    digest = hashlib.sha256()
    for source_file in source_files:
        digest.update(source_file.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(source_file.read_bytes())
    return digest.hexdigest()


def _require_commissioning_enabled() -> None:
    if os.getenv("DUET_PHYSICAL_ENABLED", "").strip().lower() != "true":
        raise DuetControllerError(
            "DUET physical movement is disabled. Enable the backend physical master switch before commissioning."
        )
    if os.getenv("DUET_COMMISSIONING_ENABLED", "").strip().lower() != "true":
        raise DuetControllerError(
            "Teacher commissioning is disabled. Set DUET_COMMISSIONING_ENABLED=true to permit the supervised test workflow."
        )


def _commissioning_is_enabled() -> bool:
    return (
        os.getenv("DUET_PHYSICAL_ENABLED", "").strip().lower() == "true"
        and os.getenv("DUET_COMMISSIONING_ENABLED", "").strip().lower() == "true"
    )


def _read_commissioning_report() -> dict:
    report_path = _commissioning_report_path()
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise DuetControllerError(
            "DUET physical execution is locked: complete and review the teacher commissioning test first."
        ) from error
    except (OSError, json.JSONDecodeError) as error:
        raise DuetControllerError(f"Could not read the DUET commissioning acceptance report: {error}") from error
    if not isinstance(report, dict):
        raise DuetControllerError("DUET commissioning acceptance report has an invalid format.")
    return report


def _write_commissioning_report(report: dict, event: str, details: dict | None = None) -> None:
    report_path = _commissioning_report_path()
    log_path = _commissioning_log_path()
    report_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary_path = report_path.with_name(f".{report_path.name}.{uuid.uuid4().hex}.tmp")
    with temporary_path.open("x", encoding="utf-8") as report_file:
        os.chmod(temporary_path, 0o600)
        report_file.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
        report_file.flush()
        os.fsync(report_file.fileno())
    os.replace(temporary_path, report_path)
    log_entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "event": event,
        "report_id": report.get("report_id"),
        "status": report.get("status"),
        **(details or {}),
    }
    with log_path.open("a", encoding="utf-8") as log_file:
        os.chmod(log_path, 0o600)
        log_file.write(json.dumps(log_entry, sort_keys=True) + "\n")
        log_file.flush()
        os.fsync(log_file.fileno())
    print(f"[DUET commissioning] {json.dumps(log_entry, sort_keys=True)}", flush=True)


def _gateway_request(command: str) -> dict:
    socket_path, _ = _gateway_configuration()
    if not command or len(command) > 512 or "\n" in command or "\r" in command:
        raise DuetControllerError("Invalid DUET local gateway request.")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(str(socket_path))
            client.sendall(f"{command}\n".encode("ascii"))
            response = bytearray()
            while len(response) <= 4096 and b"\n" not in response:
                chunk = client.recv(512)
                if not chunk:
                    break
                response.extend(chunk)
    except (OSError, UnicodeEncodeError) as error:
        raise DuetControllerError(f"DUET controller local gateway is unreachable: {error}") from error
    if len(response) > 4096 or b"\n" not in response:
        raise DuetControllerError("DUET controller local gateway returned an incomplete or oversized response.")
    try:
        result = json.loads(bytes(response).split(b"\n", 1)[0])
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DuetControllerError("DUET controller local gateway returned invalid JSON.") from error
    if not isinstance(result, dict):
        raise DuetControllerError("DUET controller local gateway returned an invalid response shape.")
    if isinstance(result.get("error"), str):
        raise DuetControllerError(f"DUET controller rejected the request: {result['error']}")
    return result


def _controller_process_lock_held(lock_path: Path) -> bool:
    try:
        descriptor = os.open(lock_path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return False
    except OSError as error:
        raise DuetControllerError(f"Could not verify DUET controller ownership lock: {error}") from error
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            return False
    finally:
        os.close(descriptor)


def _require_hardware_acceptance() -> str:
    if os.getenv("DUET_PHYSICAL_ENABLED", "").strip().lower() != "true":
        raise DuetControllerError(
            "DUET physical execution is disabled by the backend physical master switch."
        )
    policy_id = os.getenv("DUET_EXPECTED_POLICY_ID", "").strip()
    if not policy_id or policy_id == "unverified":
        raise DuetControllerError(
            "DUET_EXPECTED_POLICY_ID must be the SHA-256 identity of the deployed policy."
        )
    report = _read_commissioning_report()
    if os.getenv("DUET_HARDWARE_ACCEPTANCE_ID", "").strip() != report.get("acceptance_id"):
        raise DuetControllerError(
            "DUET normal runs remain locked until a qualified operator records the separately supervised hardware acceptance ID."
        )
    steps = report.get("steps")
    if (
        report.get("status") != "passed"
        or not isinstance(report.get("acceptance_id"), str)
        or not report.get("acceptance_id")
        or report.get("policy_id") != policy_id
        or report.get("robot_model") != DUET_ROBOT_MODEL
        or report.get("robot_id") != os.getenv("DUET_ROBOT_ID", "").strip()
        or not report.get("robot_id")
        or report.get("catalog_sha256") != _catalog_digest()
        or report.get("backend_sha256") != _backend_digest()
        or not isinstance(report.get("gateway_build_id"), str)
        or not report.get("gateway_build_id")
        or report.get("teacher_reviewed") is not True
        or not isinstance(steps, list)
        or not steps
        or any(
            step.get("status") != "passed"
            or not isinstance(step.get("review"), dict)
            or step["review"].get("passed") is not True
            or step["review"].get("physical_result_observed") is not True
            for step in steps
            if isinstance(step, dict)
        )
        or any(not isinstance(step, dict) for step in steps)
        or not isinstance(report.get("capabilities"), list)
        or "arm_targets" not in report.get("capabilities", [])
        or not {"arm_feedback", "gateway_identity"}.issubset(report.get("capabilities", []))
    ):
        raise DuetControllerError(
            "DUET physical execution is locked: the passed commissioning report does not match the deployed policy, robot, and arm catalog."
        )
    controller = _validate_controller_status(_gateway_request("STATUS"))
    if controller.get("gateway_build_id") != report["gateway_build_id"]:
        raise DuetControllerError(
            "DUET physical execution is locked: the controller gateway binary differs from the commissioned build."
        )
    return policy_id


def _commissioning_steps() -> list[dict]:
    steps = [
        {
            "id": "base-custom-vector",
            "title": "Custom bounded base vector",
            "category": "base",
            "code": "duet.move(0.05, 0.05, 0.1, 0.5)",
            "expected": "The controller applies the bounded forward, lateral, and yaw-rate vector briefly, then confirms zero velocity.",
        },
    ] + [
        {
            "id": f"base-{name}",
            "title": f"Base movement: {name.replace('_', ' ')}",
            "category": "base",
            "code": f"duet.{name}(0.5)",
            "expected": "Controller accepts the bounded command, produces the requested brief movement, then confirms zero velocity.",
        }
        for name in DUET_MOVEMENT_PRESETS
    ]
    steps.append({
        "id": "concurrent-base-arm",
        "title": "Concurrent base and arm control",
        "category": "concurrent",
        "code": (
            "with duet.concurrent():\n"
            "    duet.move(0.05, 0, 0, 0.5)\n"
            "    duet.arm_carry(2.5)"
        ),
        "expected": "The base moves briefly while the approved arm target is active; both return to rest/carry.",
    })
    steps.append({
        "id": "move-and-arm",
        "title": "Combined move-and-arm command",
        "category": "concurrent",
        "code": 'duet.move_and_arm(0.05, 0, 0, 0.5, "left_raise_mid", 1)',
        "expected": "The base moves while the bounded arm target stays active, then the base stops and the arms return to carry.",
    })
    steps.append({
        "id": "hold-until-reset",
        "title": "Hold pose until explicit reset",
        "category": "arm_reset",
        "code": (
            'duet.hold_pose_until_reset(duet.pose("both_chest_hold"))\n'
            "duet.wait(1)\n"
            "duet.reset_arms()"
        ),
        "expected": "The target remains active until reset; measured target feedback is logged and the arms return to carry.",
    })
    steps.extend(
        {
            "id": f"pose-{pose}",
            "title": f"Pose: {pose.replace('_', ' ')}",
            "category": "pose",
            "code": f'duet.hold_pose(duet.pose("{pose}"), 2.5)',
            "expected": "Arms move to the named target, measured joints approach it, and the timed hold returns to carry.",
        }
        for pose in sorted(DUET_ARM_POSES)
    )
    steps.extend(
        {
            "id": f"command-{name}",
            "title": f"Arm command: {name.replace('_', ' ')}",
            "category": "arm_command",
            "code": f"duet.{name}(2.5)",
            "expected": "Every authored stage is issued in order, measured arm feedback is logged, and arms return to carry.",
        }
        for name in sorted(DUET_ARM_COMMANDS)
    )
    steps.extend(
        {
            "id": f"gesture-{name}",
            "title": f"Legacy gesture: {(name[len('gesture_'):] if name.startswith('gesture_') else name).replace('_', ' ')}",
            "category": "legacy_gesture",
            "code": f"duet.{name}(2.5)",
            "expected": "Each mirrored DUET target is issued in order with measured feedback, then arms return to carry.",
        }
        for name in sorted(DUET_ARM_GESTURES)
    )
    steps.extend((
        {
            "id": "velocity-lease-expiry",
            "title": "Velocity lease expiry",
            "category": "lease",
            "code": None,
            "expected": "A single 100 ms base lease becomes inactive without refresh.",
        },
        {
            "id": "explicit-stop",
            "title": "Explicit stop and arm reset",
            "category": "stop",
            "code": None,
            "expected": "STOP clears velocity and arm leases; measured arms return to carry/default.",
        },
        {
            "id": "program-stop-command",
            "title": "DUET program stop command",
            "category": "program_stop",
            "code": "duet.stop()",
            "expected": "The DUET program executor reports a stopped program after its STOP request and controller zero-velocity confirmation.",
        },
    ))
    return steps


def _load_commissioning_report_or_none() -> dict | None:
    try:
        report = json.loads(_commissioning_report_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as error:
        raise DuetControllerError(f"Could not read the DUET commissioning report: {error}") from error
    if not isinstance(report, dict):
        raise DuetControllerError("DUET commissioning report has an invalid format.")
    return report


def commissioning_status() -> dict:
    with _commissioning_lock:
        report = _commissioning_state or _load_commissioning_report_or_none()
        if report is None:
            return {
                "status": "not_started",
                "steps": [],
                "current_step": None,
                "commissioning_enabled": _commissioning_is_enabled(),
            }
        result = json.loads(json.dumps(report))
        result["commissioning_enabled"] = _commissioning_is_enabled()
        return result


def commissioning_evidence() -> dict:
    report = _load_commissioning_report_or_none()
    if report is None:
        return {"report": None, "events": [], "event_log": ""}

    log_path = _commissioning_log_path()
    try:
        event_log = log_path.read_text(encoding="utf-8")
    except OSError as error:
        raise DuetControllerError(f"Could not read the DUET commissioning event log: {error}") from error
    events = []
    try:
        for line_number, line in enumerate(event_log.splitlines(), start=1):
            if line.strip():
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError(f"event at line {line_number} is not an object")
                events.append(event)
    except (json.JSONDecodeError, ValueError) as error:
        raise DuetControllerError(f"The DUET commissioning event log is invalid: {error}") from error
    return {"report": report, "events": events, "event_log": event_log}


def start_commissioning(teacher: str) -> dict:
    global _commissioning_state
    _require_commissioning_enabled()
    if not isinstance(teacher, str) or not teacher.strip():
        raise DuetControllerError("A signed-in teacher identity is required to start commissioning.")
    if _run_lock.locked():
        raise DuetControllerError("Stop the active DUET program before starting commissioning.")
    status = _validate_controller_status(_gateway_request("STATUS"))
    required_capabilities = {
        "base_velocity",
        "wait",
        "stop",
        "arm_targets",
        "arm_feedback",
        "gateway_identity",
    }
    if (
        status.get("connected") is not True
        or status.get("ready") is not True
        or status.get("control_lease") is not True
        or status.get("lowcmd_owner") != "duet"
    ):
        raise DuetControllerError(
            "Commissioning requires a ready DUET control lease and sole DUET rt/lowcmd ownership."
        )
    if status.get("motion_active") is not False:
        raise DuetControllerError("Commissioning can start only after current DUET motion has stopped.")
    if status.get("external_arm_active") is not False:
        raise DuetControllerError("Stop the external rt/arm_targets publisher before commissioning DUET arm control.")
    missing_capabilities = required_capabilities.difference(status["capabilities"])
    if missing_capabilities:
        raise DuetControllerError(
            "The DUET gateway is missing commissioning capabilities: "
            + ", ".join(sorted(missing_capabilities))
            + "."
        )
    policy_id = os.getenv("DUET_EXPECTED_POLICY_ID", "").strip()
    if not policy_id or policy_id == "unverified":
        raise DuetControllerError("Configure DUET_EXPECTED_POLICY_ID to the deployed policy SHA-256 before commissioning.")
    robot_id = os.getenv("DUET_ROBOT_ID", "").strip()
    if not robot_id or len(robot_id) > 120:
        raise DuetControllerError(
            "Configure DUET_ROBOT_ID to the target G1 serial number or classroom asset label before commissioning."
        )
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report = {
        "report_id": str(uuid.uuid4()),
        "status": "in_progress",
        "robot_model": DUET_ROBOT_MODEL,
        "robot_id": robot_id,
        "policy_id": policy_id,
        "gateway_build_id": status["gateway_build_id"],
        "catalog_sha256": _catalog_digest(),
        "backend_sha256": _backend_digest(),
        "log_path": str(_commissioning_log_path()),
        "capabilities": status["capabilities"],
        "teacher": teacher.strip()[:120],
        "teacher_reviewed": False,
        "started_at": now,
        "updated_at": now,
        "current_step": 0,
        "steps": [
            {**step, "status": "pending", "result": None, "review": None, "attempts": []}
            for step in _commissioning_steps()
        ],
        "commissioning_enabled": True,
    }
    with _commissioning_lock:
        _commissioning_state = report
        _write_commissioning_report(report, "started", {
            "teacher": report["teacher"],
            "step_count": len(report["steps"]),
            "policy_id": policy_id,
            "catalog_sha256": report["catalog_sha256"],
            "backend_sha256": report["backend_sha256"],
        })
        return json.loads(json.dumps(report))


def run_commissioning_step(step_index: int) -> dict:
    global _commissioning_state
    _require_commissioning_enabled()
    with _commissioning_lock:
        if _commissioning_state is None:
            raise DuetControllerError("Start a commissioning run before running a test step.")
        report = _commissioning_state
        if not isinstance(step_index, int) or isinstance(step_index, bool) or not 0 <= step_index < len(report["steps"]):
            raise DuetControllerError("Commissioning step index is invalid.")
        if report.get("status") != "in_progress" or report.get("current_step") != step_index:
            raise DuetControllerError("Only the current pending commissioning step can be run.")
        step = report["steps"][step_index]
        if step.get("status") not in {"pending", "awaiting_review"}:
            raise DuetControllerError("Only a pending step or an unreviewed step can be run again.")
        is_retry = step.get("status") == "awaiting_review"
        attempt_number = len(step.get("attempts", [])) + 1
        step["status"] = "running"
        report["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _write_commissioning_report(report, "step_retry_started" if is_retry else "step_started", {
            "step_index": step_index,
            "step_id": step["id"],
            "attempt": attempt_number,
            "code": step["code"],
        })

    def send_commissioning_move(lease_ms: int) -> dict:
        try:
            limits = configured_velocity_slew_limits()
        except ValueError as error:
            raise DuetControllerError(f"Invalid G1 velocity slew configuration: {error}") from error
        velocity = slew_velocity(
            (0.0, 0.0, 0.0),
            (0.05, 0.0, 0.0),
            min(COMMAND_REFRESH_SECONDS, lease_ms / 1000),
            limits,
        )
        request = f"MOVE {velocity[0]:.6f} {velocity[1]:.6f} {velocity[2]:.6f} {lease_ms}"
        return _validate_controller_status(_gateway_request(request))

    try:
        if step["category"] == "lease":
            moving_status = send_commissioning_move(100)
            if moving_status.get("motion_active") is not True:
                raise DuetControllerError("Controller did not confirm motion before the 100 ms lease-expiry check.")
            time.sleep(0.35)
            result = _validate_controller_status(_gateway_request("STATUS"))
            if result.get("motion_active") is not False:
                raise DuetControllerError("Velocity remained active after its 100 ms lease expired.")
            _stop_gateway_command()
            test_result = {"status": "completed", "motion_active_after_expiry": False}
        elif step["category"] == "stop":
            moving_status = send_commissioning_move(500)
            if moving_status.get("motion_active") is not True:
                raise DuetControllerError("Controller did not confirm the brief movement before STOP test.")
            stopped_status = _stop_gateway_command()
            test_result = {
                "status": "completed",
                "motion_active_after_stop": stopped_status.get("motion_active"),
                "measured_joints": stopped_status.get("measured_joints"),
            }
        else:
            test_result = execute_program(step["code"], commissioning=True)
            expected_status = "stopped" if step["category"] == "program_stop" else "completed"
            if test_result.get("status") != expected_status:
                raise DuetControllerError("Commissioning test command did not complete normally.")
        with _commissioning_lock:
            report = _commissioning_state
            step = report["steps"][step_index]
            feedback = test_result.get("armTelemetry", [])
            if step["category"] in {"pose", "arm_command", "legacy_gesture", "concurrent", "arm_reset"} and not feedback:
                raise DuetControllerError(
                    "The controller returned no measured arm feedback for this arm test."
                )
            step["status"] = "awaiting_review"
            step["result"] = test_result
            step["feedback_within_tolerance"] = all(
                item.get("maximumErrorRad", float("inf")) <= 0.25
                for item in feedback
            )
            step.setdefault("attempts", []).append({
                "attempt": attempt_number,
                "result": test_result,
                "feedback_within_tolerance": step["feedback_within_tolerance"],
                "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })
            report["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            _write_commissioning_report(report, "step_completed", {
                "step_index": step_index,
                "step_id": step["id"],
                "attempt": attempt_number,
                "result": test_result,
                "feedback_within_tolerance": step["feedback_within_tolerance"],
            })
            return json.loads(json.dumps(report))
    except Exception as error:
        failure = error if isinstance(error, DuetControllerError) else DuetControllerError(
            f"Unexpected commissioning runtime error ({type(error).__name__}): {error}"
        )
        stop_error = None
        try:
            _stop_gateway_command()
        except DuetControllerError as caught_stop_error:
            stop_error = caught_stop_error
        with _commissioning_lock:
            report = _commissioning_state
            if (
                report is not None
                and report.get("status") == "in_progress"
                and report.get("current_step") == step_index
                and report["steps"][step_index].get("status") == "running"
            ):
                report["steps"][step_index]["status"] = "failed"
                report["steps"][step_index]["error"] = str(failure)
                report["status"] = "failed"
                report["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                _write_commissioning_report(report, "step_failed", {
                    "step_index": step_index,
                    "step_id": report["steps"][step_index]["id"],
                    "error": str(failure),
                    "stop_error": str(stop_error) if stop_error else None,
                })
        if stop_error:
            raise DuetControllerError(
                f"Commissioning step failed: {failure}. Controller stop confirmation also failed: {stop_error}"
            ) from stop_error
        if failure is error:
            raise
        raise failure from error


def review_commissioning_step(
    step_index: int,
    passed: bool,
    observed: bool,
    teacher: str,
    observed_result: str,
    notes: str = "",
) -> dict:
    global _commissioning_state
    if not isinstance(step_index, int) or isinstance(step_index, bool) or step_index < 0:
        raise DuetControllerError("Commissioning step index is invalid.")
    if not isinstance(passed, bool) or not isinstance(observed, bool):
        raise DuetControllerError("Commissioning review requires explicit pass/fail and physical-observation answers.")
    if not isinstance(teacher, str) or not teacher.strip():
        raise DuetControllerError("A signed-in teacher identity is required to review commissioning.")
    if not isinstance(observed_result, str) or not observed_result.strip() or len(observed_result) > 1000:
        raise DuetControllerError("A physical observed result of 1–1000 characters is required.")
    if not isinstance(notes, str) or len(notes) > 1000:
        raise DuetControllerError("Commissioning review notes must be no more than 1000 characters.")
    if passed and not observed:
        raise DuetControllerError("A commissioning step cannot pass until the teacher confirms observing its physical result.")
    with _commissioning_lock:
        if _commissioning_state is None:
            raise DuetControllerError("No active commissioning run is available to review.")
        report = _commissioning_state
        if report.get("status") != "in_progress" or report.get("current_step") != step_index:
            raise DuetControllerError("Only the current commissioning step can be reviewed.")
        step = report["steps"][step_index]
        if step.get("status") != "awaiting_review":
            raise DuetControllerError("Run the current commissioning step before reviewing it.")
        if passed and step.get("feedback_within_tolerance") is False:
            raise DuetControllerError(
                "Arm feedback exceeded 0.25 rad from at least one requested target; mark this step failed and review the logs."
            )
    stop_result = None if passed else stop_controller()
    with _commissioning_lock:
        report = _commissioning_state
        if report is None or report.get("status") != "in_progress" or report.get("current_step") != step_index:
            raise DuetControllerError("Commissioning state changed while saving the teacher review.")
        step = report["steps"][step_index]
        step["review"] = {
            "passed": passed,
            "physical_result_observed": observed,
            "observed_result": observed_result.strip(),
            "notes": notes.strip(),
            "teacher": teacher.strip()[:120],
            "reviewed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if not passed:
            step["status"] = "failed"
            report["status"] = "failed"
        else:
            step["status"] = "passed"
            report["current_step"] += 1
            if report["current_step"] == len(report["steps"]):
                report["status"] = "passed"
                report["teacher_reviewed"] = True
                report["acceptance_id"] = str(uuid.uuid4())
                report["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        report["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _write_commissioning_report(report, "step_reviewed", {
            "step_index": step_index,
            "step_id": step["id"],
            "passed": passed,
            "physical_result_observed": observed,
            "observed_result": observed_result.strip(),
            "teacher": teacher.strip()[:120],
            "notes": notes.strip(),
            "acceptance_id": report.get("acceptance_id"),
            "controller_stop": stop_result,
        })
        return json.loads(json.dumps(report))


def abort_commissioning(teacher: str) -> dict:
    global _commissioning_state
    if not isinstance(teacher, str) or not teacher.strip():
        raise DuetControllerError("A signed-in teacher identity is required to abort commissioning.")
    stopped = stop_controller()
    with _commissioning_lock:
        if _commissioning_state is None:
            raise DuetControllerError("No active commissioning run is available to abort.")
        _commissioning_state["status"] = "aborted"
        _commissioning_state["aborted_by"] = teacher.strip()[:120]
        _commissioning_state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _write_commissioning_report(_commissioning_state, "aborted", {
            "teacher": teacher.strip()[:120],
            "controller_stop": stopped,
        })
        return json.loads(json.dumps(_commissioning_state))


def _finite_number(value: ast.AST, label: str) -> float:
    sign = 1.0
    if isinstance(value, ast.UnaryOp) and isinstance(value.op, (ast.USub, ast.UAdd)):
        sign = -1.0 if isinstance(value.op, ast.USub) else 1.0
        value = value.operand
    if not isinstance(value, ast.Constant) or isinstance(value.value, bool):
        raise DuetControllerError(f"{label} must be a numeric literal.")
    if not isinstance(value.value, (int, float)):
        raise DuetControllerError(f"{label} must be a numeric literal.")
    number = sign * float(value.value)
    if not (-1e6 < number < 1e6):
        raise DuetControllerError(f"{label} is outside the supported numeric range.")
    return number


def _named_pose_argument(value: ast.AST, label: str) -> str:
    if (
        not isinstance(value, ast.Call)
        or not isinstance(value.func, ast.Attribute)
        or not isinstance(value.func.value, ast.Name)
        or value.func.value.id != "duet"
        or value.func.attr != "pose"
        or value.keywords
        or len(value.args) != 1
        or not isinstance(value.args[0], ast.Constant)
        or not isinstance(value.args[0].value, str)
    ):
        raise DuetProgramValidationError(
            f"{label} must use a named draggable pose target, e.g. duet.pose(\"left_raise_mid\")."
        )
    pose_name = value.args[0].value.strip().lower()
    if pose_name not in DUET_ARM_POSE_TARGETS:
        raise DuetProgramValidationError(f"Unsupported DUET arm pose '{pose_name}'.")
    return pose_name


def _distance_condition(statement: ast.If) -> dict:
    comparison = statement.test
    if (
        not isinstance(comparison, ast.Compare)
        or len(comparison.ops) != 1
        or len(comparison.comparators) != 1
    ):
        raise DuetProgramValidationError(
            "DUET conditions must compare a front or rear distance sensor with one numeric threshold."
        )
    sensor = comparison.left
    if (
        not isinstance(sensor, ast.Call)
        or not isinstance(sensor.func, ast.Attribute)
        or not isinstance(sensor.func.value, ast.Name)
        or sensor.func.value.id != "duet"
        or sensor.func.attr not in {"front_distance_m", "rear_distance_m"}
        or sensor.args
        or sensor.keywords
    ):
        raise DuetProgramValidationError(
            "Distance conditions may only read duet.front_distance_m() or duet.rear_distance_m()."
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
    threshold_node = comparison.comparators[0]
    if operator is None:
        raise DuetProgramValidationError(
            "Distance conditions support <, <=, >, >=, ==, and != comparisons only."
        )
    if (
        not isinstance(threshold_node, ast.Constant)
        or isinstance(threshold_node.value, bool)
        or not isinstance(threshold_node.value, (int, float))
        or not math.isfinite(float(threshold_node.value))
        or not 0.1 <= float(threshold_node.value) <= 40
    ):
        raise DuetProgramValidationError(
            "Distance thresholds must be numeric literals between 0.1 and 40 meters."
        )
    return {
        "type": "distance_condition",
        "sensor": sensor.func.attr,
        "operator": operator,
        "threshold": float(threshold_node.value),
    }


def _distance_condition_result(sample: dict, operator: str, threshold: float) -> bool:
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


def _arm_motion_command(
    method: str,
    poses: tuple[str, ...],
    duration: float,
    *,
    return_to_carry: bool = False,
) -> dict:
    command = {
        "type": "arm_trajectory",
        "gesture": method,
        "arm_commands": [
            {
                "type": "arm_target",
                "pose": pose,
                "target": DUET_ARM_POSE_TARGETS[pose],
                "duration_s": duration,
            }
            for pose in poses
        ],
    }
    if return_to_carry:
        command["return_to_carry"] = True
    return command


def _command_from_call(call: ast.Call, line_number: int) -> dict | list[dict]:
    function = call.func
    if (
        not isinstance(function, ast.Attribute)
        or not isinstance(function.value, ast.Name)
        or function.value.id != "duet"
    ):
        raise DuetControllerError(f"Only duet.* commands are allowed (line {line_number}).")
    if call.keywords:
        raise DuetControllerError(f"Keyword arguments are not supported (line {line_number}).")
    method = function.attr
    args = call.args

    if method == "turn_around_180":
        if args:
            raise DuetProgramValidationError(
                f"duet.turn_around_180 takes no arguments (line {line_number})."
            )
        yaw_rate = DUET_MOVEMENT_PRESETS["turn_left"][2]
        remaining = math.pi / yaw_rate
        segments = []
        while remaining > 0.0005:
            duration = min(3.0, remaining)
            segments.append({
                "type": "move",
                "vx_mps": 0.0,
                "vy_mps": 0.0,
                "yaw_rate_rps": yaw_rate,
                "duration_s": duration,
            })
            remaining -= duration
        return segments

    if method in {"hold_pose", "hold_pose_until_reset"}:
        expected = 2 if method == "hold_pose" else 1
        if len(args) != expected:
            raise DuetProgramValidationError(
                f"duet.{method} expects {expected} argument{'s' if expected != 1 else ''} (line {line_number})."
            )
        pose_name = _named_pose_argument(args[0], f"duet.{method}")
        duration = _finite_number(args[1], "arm pose hold duration") if expected == 2 else None
        if duration is not None and not 1 <= duration <= 30:
            raise DuetProgramValidationError("arm pose hold duration must be between 1 and 30 seconds.")
        return {
            "type": "arm_target_hold",
            "pose": pose_name,
            "target": DUET_ARM_POSE_TARGETS[pose_name],
            "duration_s": duration,
            "until_reset": expected == 1,
        }
    if method == "reset_arms" and not args:
        return {"type": "reset_arms"}
    if method == "pose":
        raise DuetProgramValidationError("duet.pose() is a pose target; place it inside a pose hold command.")
    if method == "move" and len(args) == 4:
        vx = _finite_number(args[0], "forward m/s")
        vy = _finite_number(args[1], "lateral m/s")
        yaw_rate = _finite_number(args[2], "yaw rad/s")
        duration = _finite_number(args[3], "duration")
        if not -0.2 <= vx <= 0.3:
            raise DuetControllerError("forward m/s must be between -0.2 and 0.3.")
        if not -0.15 <= vy <= 0.15:
            raise DuetControllerError("lateral m/s must be between -0.15 and 0.15.")
        if not -0.35 <= yaw_rate <= 0.35:
            raise DuetControllerError("yaw rad/s must be between -0.35 and 0.35.")
        if not 0.1 <= duration <= 3:
            raise DuetControllerError("duration must be between 0.1 and 3 seconds.")
        return {
            "type": "move",
            "vx_mps": vx,
            "vy_mps": vy,
            "yaw_rate_rps": yaw_rate,
            "duration_s": duration,
        }
    if method == "move_and_arm" and len(args) == 6:
        vx = _finite_number(args[0], "forward m/s")
        vy = _finite_number(args[1], "lateral m/s")
        yaw_rate = _finite_number(args[2], "yaw rad/s")
        move_duration = _finite_number(args[3], "move duration")
        pose = args[4]
        if not isinstance(pose, ast.Constant) or not isinstance(pose.value, str):
            raise DuetControllerError("arm pose must be a named preset string.")
        pose_name = pose.value.strip().lower()
        arm_duration = _finite_number(args[5], "arm pose lease duration")
        if not -0.2 <= vx <= 0.3:
            raise DuetControllerError("forward m/s must be between -0.2 and 0.3.")
        if not -0.15 <= vy <= 0.15:
            raise DuetControllerError("lateral m/s must be between -0.15 and 0.15.")
        if not -0.35 <= yaw_rate <= 0.35:
            raise DuetControllerError("yaw rad/s must be between -0.35 and 0.35.")
        if not 0.1 <= move_duration <= 2.5:
            raise DuetControllerError("move duration must be between 0.1 and 2.5 seconds.")
        if pose_name not in DUET_ARM_POSES:
            raise DuetControllerError(f"Unsupported DUET arm pose '{pose_name}'.")
        if not 1 <= arm_duration <= 3:
            raise DuetControllerError("arm pose lease duration must be between 1 and 3 seconds.")
        if arm_duration < move_duration + 0.25:
            raise DuetControllerError("arm pose lease must exceed move duration by at least 0.25 seconds.")
        return {
            "type": "move_and_arm",
            "vx_mps": vx,
            "vy_mps": vy,
            "yaw_rate_rps": yaw_rate,
            "duration_s": move_duration,
            "pose": pose_name,
            "arm_duration_s": arm_duration,
        }
    if method in DUET_MOVEMENT_PRESETS and len(args) == 1:
        duration = _finite_number(args[0], "duration")
        if not 0.1 <= duration <= 3:
            raise DuetControllerError("duration must be between 0.1 and 3 seconds.")
        vx, vy, yaw_rate = DUET_MOVEMENT_PRESETS[method]
        return {
            "type": "move",
            "vx_mps": vx,
            "vy_mps": vy,
            "yaw_rate_rps": yaw_rate,
            "duration_s": duration,
        }
    if method == "arm_pose" and len(args) == 2:
        pose = args[0]
        if not isinstance(pose, ast.Constant) or not isinstance(pose.value, str):
            raise DuetControllerError("arm pose must be a named preset string.")
        pose_name = pose.value.strip().lower()
        if pose_name not in DUET_ARM_POSES:
            raise DuetControllerError(f"Unsupported DUET arm pose '{pose_name}'.")
        duration = _finite_number(args[1], "arm pose lease duration")
        if not 1 <= duration <= 3:
            raise DuetControllerError("arm pose lease duration must be between 1 and 3 seconds.")
        return _arm_motion_command(method, (pose_name,), duration)
    if method in DUET_ARM_GESTURES and len(args) == 1:
        duration = _finite_number(args[0], "seconds per gesture pose")
        if not 1 <= duration <= 3:
            raise DuetControllerError("seconds per gesture pose must be between 1 and 3 seconds.")
        return {
            "type": "arm_trajectory",
            "gesture": method,
            "return_to_carry": True,
            "arm_commands": [
                {
                    "type": "arm_target",
                    "pose": step["pose"],
                    "target": step["target"],
                    "duration_s": duration,
                }
                for step in DUET_ARM_GESTURES[method]
            ],
        }
    if method in DUET_ARM_COMMANDS and len(args) == 1:
        duration = _finite_number(args[0], "arm pose lease duration")
        if not 1 <= duration <= 3:
            raise DuetControllerError("arm pose lease duration must be between 1 and 3 seconds.")
        return _arm_motion_command(
            method,
            DUET_ARM_COMMANDS[method],
            duration,
            return_to_carry=method not in {"arm_carry", "arm_reach", "arm_box_hold"},
        )
    if method == "arm_motion" and len(args) == 2:
        motion = args[0]
        if not isinstance(motion, ast.Constant) or not isinstance(motion.value, str):
            raise DuetControllerError("arm motion must be a named preset string.")
        motion_name = motion.value.strip().lower()
        poses = DUET_ARM_MOTIONS.get(motion_name)
        if poses is None:
            raise DuetControllerError(
                f"Unsupported DUET arm motion '{motion_name}'."
            )
        duration = _finite_number(args[1], "arm pose lease duration")
        if not 1 <= duration <= 3:
            raise DuetControllerError("arm pose lease duration must be between 1 and 3 seconds.")
        if isinstance(poses, dict):
            poses = poses.get("mid", tuple())
        return _arm_motion_command(motion_name, poses, duration, return_to_carry=True)
    if method in {"wave_left", "wave_right", "raise_left_arm", "raise_right_arm", "raise_both_arms"} and len(args) == 2:
        level = args[0]
        if not isinstance(level, ast.Constant) or not isinstance(level.value, str):
            raise DuetControllerError(f"{method} requires a named level string.")
        level_name = level.value.strip().lower()
        if level_name not in DUET_ARM_LEVELS:
            raise DuetControllerError(f"Unsupported DUET arm level '{level_name}'.")
        duration = _finite_number(args[1], "arm pose lease duration")
        if not 1 <= duration <= 3:
            raise DuetControllerError("arm pose lease duration must be between 1 and 3 seconds.")
        poses = DUET_ARM_MOTIONS[method][level_name]
        return _arm_motion_command(method, poses, duration, return_to_carry=True)
    if method == "wait" and len(args) == 1:
        duration = _finite_number(args[0], "duration")
        if not 0.1 <= duration <= 20:
            raise DuetControllerError("wait duration must be between 0.1 and 20 seconds.")
        return {"type": "wait", "duration_s": duration}
    if method == "stop" and not args:
        return {"type": "stop"}
    if method not in {"move", "move_and_arm", *DUET_MOVEMENT_PRESETS, "arm_pose", "arm_motion", "wait", "stop"}:
        raise DuetControllerError(f"Unknown DUET command 'duet.{method}' (line {line_number}).")
    raise DuetControllerError(f"duet.{method} has an invalid number of arguments (line {line_number}).")


def _parse_duet_program(code: str) -> list[dict]:
    if not isinstance(code, str) or len(code) > 20_000:
        raise DuetControllerError("DUET program must be text no longer than 20,000 characters.")
    try:
        tree = ast.parse(code or "", mode="exec")
    except SyntaxError as error:
        raise DuetControllerError(f"Invalid DUET program syntax on line {error.lineno}.") from error

    def command_count(command: dict) -> int:
        if command.get("type") == "distance_condition":
            return 1 + max(
                sum(command_count(child) for child in command["then"]),
                sum(command_count(child) for child in command["else"]),
            )
        if command.get("type") == "concurrent":
            return 1 + len(command["arm_commands"])
        if command.get("type") == "arm_trajectory":
            return len(command["arm_commands"])
        return 1

    def visit(statements: list[ast.stmt], depth: int = 0) -> list[dict]:
        if depth > 5:
            raise DuetControllerError("DUET programs may be nested at most five levels.")
        parsed: list[dict] = []
        for statement in statements:
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                command = _command_from_call(statement.value, statement.lineno)
                parsed.extend(command if isinstance(command, list) else [command])
            elif isinstance(statement, ast.If):
                condition = _distance_condition(statement)
                if not statement.body:
                    raise DuetProgramValidationError(
                        f"Distance condition on line {statement.lineno} has no body."
                    )
                condition["then"] = visit(statement.body, depth + 1)
                condition["else"] = visit(statement.orelse, depth + 1) if statement.orelse else []
                parsed.append(condition)
            elif (
                isinstance(statement, ast.With)
                and len(statement.items) == 1
                and statement.items[0].optional_vars is None
                and isinstance(statement.items[0].context_expr, ast.Call)
                and isinstance(statement.items[0].context_expr.func, ast.Attribute)
                and isinstance(statement.items[0].context_expr.func.value, ast.Name)
                and statement.items[0].context_expr.func.value.id == "duet"
                and statement.items[0].context_expr.func.attr == "concurrent"
                and not statement.items[0].context_expr.args
                and not statement.items[0].context_expr.keywords
            ):
                body = statement.body
                if len(body) != 2 or any(
                    not isinstance(item, ast.Expr) or not isinstance(item.value, ast.Call)
                    for item in body
                ):
                    raise DuetControllerError(
                        f"Concurrent action on line {statement.lineno} must contain exactly one locomotion and one arm command."
                    )
                first = _command_from_call(body[0].value, body[0].lineno)
                second = _command_from_call(body[1].value, body[1].lineno)
                children = [first, second]
                movement = next(
                    (child for child in children if isinstance(child, dict) and child.get("type") == "move"),
                    None,
                )
                gesture = next(
                    (
                        child if isinstance(child, list) else (
                            child.get("arm_commands") or [child] if isinstance(child, dict)
                            and child.get("type") in {"arm_trajectory", "arm_target_hold"}
                            else None
                        )
                        for child in children
                        if (
                            isinstance(child, list) and child and all(
                                item.get("type") in {"arm_pose", "arm_target"} for item in child
                            )
                        ) or (
                            isinstance(child, dict)
                            and child.get("type") in {"arm_trajectory", "arm_target_hold"}
                        )
                    ),
                    None,
                )
                if movement is None or gesture is None:
                    raise DuetControllerError(
                        f"Concurrent action on line {statement.lineno} needs one supported locomotion command and one arm gesture."
                    )
                parsed.append({
                    "type": "concurrent",
                    "movement": movement,
                    "arm_commands": gesture,
                })
            elif (
                isinstance(statement, ast.For)
                and isinstance(statement.target, ast.Name)
                and statement.target.id == "_"
                and isinstance(statement.iter, ast.Call)
                and isinstance(statement.iter.func, ast.Name)
                and statement.iter.func.id == "range"
                and len(statement.iter.args) == 1
                and not statement.iter.keywords
                and isinstance(statement.iter.args[0], ast.Constant)
                and isinstance(statement.iter.args[0].value, int)
                and not isinstance(statement.iter.args[0].value, bool)
            ):
                repeat_count = statement.iter.args[0].value
                if not 1 <= repeat_count <= 20:
                    raise DuetControllerError(f"Loop count on line {statement.lineno} must be between 1 and 20.")
                if statement.orelse:
                    raise DuetControllerError("DUET loops may not contain else clauses.")
                nested = visit(statement.body, depth + 1)
                if not nested:
                    raise DuetControllerError(f"Loop on line {statement.lineno} has no commands.")
                parsed.extend(nested * repeat_count)
            else:
                raise DuetControllerError(f"Unsupported DUET statement on line {getattr(statement, 'lineno', 1)}.")
            expanded_count = sum(command_count(item) for item in parsed)
            if expanded_count > MAX_EXPANDED_COMMANDS:
                raise DuetControllerError(f"DUET programs may contain at most {MAX_EXPANDED_COMMANDS} expanded commands.")
        return parsed

    commands = visit(tree.body)
    if not commands:
        raise DuetControllerError("DUET program contains no commands.")

    pose_held_until_reset = False
    for command in commands:
        arm_commands = command.get("arm_commands", []) if command.get("type") == "concurrent" else (
            command.get("arm_commands", []) if command.get("type") == "arm_trajectory" else [command]
        )
        starts_arm_motion = any(
            item.get("type") in {"arm_pose", "arm_target", "arm_target_hold", "arm_trajectory"}
            for item in arm_commands
        )
        if pose_held_until_reset and starts_arm_motion:
            raise DuetProgramValidationError(
                "Reset arms with duet.reset_arms() before starting another arm motion."
            )
        if command.get("type") == "reset_arms":
            pose_held_until_reset = False
        elif any(item.get("type") == "arm_target_hold" and item.get("until_reset") for item in arm_commands):
            pose_held_until_reset = True
    def validate_stop_placement(sequence: list[dict], final_in_parent: bool = True) -> None:
        for index, command in enumerate(sequence):
            final = final_in_parent and index == len(sequence) - 1
            if command["type"] == "stop" and not final:
                raise DuetProgramValidationError(
                    "duet.stop() must be the final command on every execution path."
                )
            if command["type"] == "distance_condition":
                validate_stop_placement(command["then"], final)
                validate_stop_placement(command["else"], final)
            elif command["type"] == "concurrent":
                continue

    validate_stop_placement(commands)

    def validate_arm_reset_flow(sequence: list[dict], possible_states: set[bool]) -> set[bool]:
        states = possible_states
        for command in sequence:
            if command["type"] == "distance_condition":
                states = (
                    validate_arm_reset_flow(command["then"], set(states))
                    | validate_arm_reset_flow(command["else"], set(states))
                )
                continue
            if command["type"] == "concurrent":
                arm_commands = command["arm_commands"]
            elif command["type"] == "arm_trajectory":
                arm_commands = command["arm_commands"]
            else:
                arm_commands = [command]
            starts_arm_motion = any(
                item.get("type") in {"arm_pose", "arm_target", "arm_target_hold", "arm_trajectory"}
                for item in arm_commands
            )
            if True in states and starts_arm_motion:
                raise DuetProgramValidationError(
                    "Reset arms with duet.reset_arms() before starting another arm motion."
                )
            if command["type"] == "reset_arms":
                states = {False}
            elif any(
                item.get("type") == "arm_target_hold" and item.get("until_reset")
                for item in arm_commands
            ):
                states = {True}
        return states

    validate_arm_reset_flow(commands, {False})

    def command_arm_commands(command: dict) -> list[dict]:
        if command.get("type") in {"concurrent", "arm_trajectory"}:
            return command.get("arm_commands", [])
        return [command]

    def command_duration(command: dict) -> float:
        command_type = command.get("type")
        if command_type in {"wait", "move", "move_and_arm"}:
            return float(command.get("duration_s") or 0)
        if command_type == "concurrent":
            arm_duration = sum(item.get("duration_s", 0) for item in command_arm_commands(command))
            return max(float(command["movement"]["duration_s"]), arm_duration)
        if command_type == "arm_trajectory":
            return sum(item.get("duration_s", 0) for item in command_arm_commands(command))
        if command_type in {"arm_pose", "arm_target_hold"}:
            return float(command.get("duration_s") or 0)
        return 0.0

    def starts_arm_motion(command: dict) -> bool:
        if command.get("type") == "reset_arms":
            return True
        return any(
            item.get("type") in {"arm_pose", "arm_target", "arm_target_hold", "arm_trajectory"}
            for item in command_arm_commands(command)
        )

    def is_auto_held_gesture(command: dict) -> bool:
        arm_commands = command_arm_commands(command)
        return (
            command.get("type") == "arm_trajectory"
            and command.get("return_to_carry") is True
            and bool(arm_commands)
            and arm_commands[-1].get("pose") != "carry"
        )

    def advance_gesture_hold(
        sequence: list[dict],
        states: list[dict],
    ) -> tuple[list[dict], dict | None]:
        for command in sequence:
            if command.get("type") == "distance_condition":
                branches = [
                    advance_gesture_hold(branch, [dict(state) for state in states])
                    for branch in (command["then"], command["else"])
                ]
                conflict = next((branch[1] for branch in branches if branch[1]), None)
                if conflict:
                    return states, conflict
                states = [
                    state
                    for branch_states, _ in branches
                    for state in branch_states
                ]
                states = list({
                    (round(state["remaining"], 3), state["gesture"]): state
                    for state in states
                }.values())
                continue

            arm_reset = command.get("type") == "reset_arms"
            arm_motion = starts_arm_motion(command)
            next_states = []
            for state in states:
                if state["remaining"] > 0 and arm_motion:
                    next_action = (
                        "reset arms"
                        if arm_reset
                        else str(command.get("gesture") or command.get("type") or "arm movement").replace("_", " ")
                    )
                    return states, {
                        "gesture": state["gesture"],
                        "next": next_action,
                        "remaining": state["remaining"],
                    }
                if arm_reset:
                    next_states.append({"remaining": 0.0, "gesture": None})
                elif is_auto_held_gesture(command):
                    next_states.append({"remaining": 20.0, "gesture": command.get("gesture")})
                else:
                    duration = command_duration(command)
                    next_states.append({
                        "remaining": max(0.0, state["remaining"] - duration),
                        "gesture": state["gesture"] if state["remaining"] > duration else None,
                    })
            states = list({
                (round(state["remaining"], 3), state["gesture"]): state
                for state in next_states
            }.values())
        return states, None

    _, gesture_conflict = advance_gesture_hold(commands, [{"remaining": 0.0, "gesture": None}])
    if gesture_conflict:
        raise DuetProgramValidationError(
            f"Cannot submit or run this sequence: the "
            f"{str(gesture_conflict['gesture']).replace('_', ' ')} gesture is still holding its arms "
            f"for about {gesture_conflict['remaining']:.1f} more seconds. "
            f"The arm movement \"{gesture_conflict['next']}\" cannot run during that 20-second hold. "
            "Add a wait until the gesture returns to its default/carry position, or move "
            f'"{gesture_conflict["next"]}" after it.'
        )

    return commands


def parse_duet_program(code: str) -> list[dict]:
    try:
        return _parse_duet_program(code)
    except DuetProgramValidationError:
        raise
    except DuetControllerError as error:
        raise DuetProgramValidationError(str(error)) from error


def _validate_controller_status(status: dict) -> dict:
    expected_policy_id = os.getenv("DUET_EXPECTED_POLICY_ID", "").strip()
    if not expected_policy_id:
        raise DuetControllerError("DUET_EXPECTED_POLICY_ID is not configured for the deployed policy.")
    if status.get("protocol") != DUET_PROTOCOL:
        raise DuetControllerError(f"DUET controller protocol must be {DUET_PROTOCOL}.")
    if status.get("robot_model") != DUET_ROBOT_MODEL:
        raise DuetControllerError(f"Connected robot must report model {DUET_ROBOT_MODEL}.")
    if status.get("policy_id") != expected_policy_id:
        raise DuetControllerError("DUET controller policy identity does not match DUET_EXPECTED_POLICY_ID.")
    if status.get("lowcmd_owner") not in {"duet", "none", "unknown"}:
        raise DuetControllerError("DUET controller reported an invalid rt/lowcmd owner.")
    if not all(
        isinstance(status.get(field), bool)
        for field in ("connected", "ready", "motion_active", "control_lease")
    ):
        raise DuetControllerError(
            "DUET controller must report boolean connected, ready, motion_active, and control_lease fields."
        )
    capabilities = status.get("capabilities")
    if (
        not isinstance(capabilities, list)
        or not all(isinstance(capability, str) for capability in capabilities)
        or len(capabilities) != len(set(capabilities))
        or not DUET_BASE_CAPABILITIES.issubset(capabilities)
        or not set(capabilities).issubset(DUET_ALLOWED_CAPABILITIES)
    ):
        raise DuetControllerError("DUET controller capabilities do not match the approved command allowlist.")
    if "fsm_control" in capabilities:
        current_fsm_id = status.get("current_fsm_id")
        if (
            isinstance(current_fsm_id, bool)
            or not isinstance(current_fsm_id, int)
            or current_fsm_id not in {0, *DUET_FSM_STATES.values()}
        ):
            raise DuetControllerError("A DUET FSM-capable controller must report its current FSM identifier.")
        current_fsm_age_ms = status.get("current_fsm_age_ms")
        if (
            isinstance(current_fsm_age_ms, bool)
            or not isinstance(current_fsm_age_ms, int)
            or current_fsm_age_ms < 0
        ):
            raise DuetControllerError("A DUET FSM-capable controller must report its current state age.")
    if "arm_pose" in capabilities and not isinstance(status.get("arm_pose_active"), bool):
        raise DuetControllerError("An arm-pose capable controller must report boolean arm_pose_active status.")
    if "arm_targets" in capabilities and not isinstance(status.get("arm_targets_active"), bool):
        raise DuetControllerError("An arm-target capable controller must report boolean arm_targets_active status.")
    if "arm_targets" in capabilities and not isinstance(status.get("external_arm_active"), bool):
        raise DuetControllerError("An arm-target capable controller must report external rt/arm_targets activity.")
    if "arm_feedback" in capabilities:
        measured_joints = status.get("measured_joints")
        if (
            not isinstance(measured_joints, list)
            or len(measured_joints) != 10
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                for value in measured_joints
            )
        ):
            raise DuetControllerError("An arm-feedback capable controller must report ten finite measured joint positions.")
    if "gateway_identity" in capabilities:
        gateway_build_id = status.get("gateway_build_id")
        if (
            not isinstance(gateway_build_id, str)
            or len(gateway_build_id) != 71
            or not gateway_build_id.startswith("sha256:")
            or any(character not in "0123456789abcdef" for character in gateway_build_id[7:])
        ):
            raise DuetControllerError("A gateway-identity capable controller must report its SHA-256 build identity.")
    if status.get("ready") is True and status.get("connected") is not True:
        raise DuetControllerError("A ready DUET controller must also report connected.")
    if status.get("control_lease") is True and status.get("ready") is not True:
        raise DuetControllerError("A DUET control lease requires a ready controller.")
    if (
        status.get("connected") is True
        or status.get("ready") is True
        or status.get("motion_active") is True
        or status.get("control_lease") is True
    ) and status.get("lowcmd_owner") != "duet":
        raise DuetControllerError("An active DUET controller must be the sole rt/lowcmd owner.")
    if status.get("lowcmd_owner") == "unknown":
        raise DuetControllerError("DUET controller ownership is unknown.")
    return status


def controller_status() -> dict:
    try:
        socket_path, lock_path = _gateway_configuration()
    except DuetControllerError as error:
        return {
            "status": "unavailable",
            "connected": False,
            "ready": False,
            "controlLease": False,
            "motionOwner": "unknown",
            "motionActive": None,
            "programActive": _run_lock.locked(),
            "error": str(error),
        }
    try:
        status = _gateway_request("STATUS")
    except DuetControllerError as error:
        try:
            controller_running = _controller_process_lock_held(lock_path)
        except DuetControllerError as lock_error:
            return {
                "status": "unavailable",
                "connected": False,
                "ready": False,
                "controlLease": False,
                "motionOwner": "unknown",
                "motionActive": None,
                "programActive": _run_lock.locked(),
                "error": str(lock_error),
            }
        if not controller_running:
            return {
                "status": "disconnected",
                "connected": False,
                "ready": False,
                "controlLease": False,
                "motionOwner": "none",
                "motionActive": False,
                "programActive": _run_lock.locked(),
                "error": (
                    "DUET controller gateway is not running or its socket is unavailable: "
                    f"{error}. Start the DUET gateway with DUET_GATEWAY_ENABLED=true and ensure "
                    "it shares DUET_CONTROL_DIR with the backend."
                ),
            }
        return {
            "status": "unavailable",
            "connected": False,
            "ready": False,
            "controlLease": False,
            "motionOwner": "unknown",
            "motionActive": None,
            "programActive": _run_lock.locked(),
            "error": str(error),
        }
    try:
        _validate_controller_status(status)
    except DuetControllerError as error:
        return {
            "status": "unavailable",
            "connected": False,
            "ready": False,
            "controlLease": False,
            "motionOwner": "unknown",
            "motionActive": None,
            "programActive": _run_lock.locked(),
            "error": str(error),
        }
    return {
        "status": "connected" if status.get("connected") is True else "disconnected",
        "connected": status.get("connected") is True,
        "ready": status.get("ready") is True,
        "controlLease": status.get("control_lease") is True,
        "motionOwner": status.get("lowcmd_owner"),
        "motionActive": status.get("motion_active") is True,
        "armPoseActive": status.get("arm_pose_active") is True,
        "armTargetsActive": status.get("arm_targets_active") is True,
        "externalArmActive": status.get("external_arm_active") is True,
        "measuredJoints": status.get("measured_joints"),
        "fsmControlAvailable": "fsm_control" in status.get("capabilities", []),
        "currentFsmId": status.get("current_fsm_id"),
        "currentFsmAgeMs": status.get("current_fsm_age_ms"),
        "programActive": _run_lock.locked(),
        "robotModel": status.get("robot_model"),
        "policyId": status.get("policy_id"),
        "gatewayBuildId": status.get("gateway_build_id"),
        "capabilities": status.get("capabilities", []),
        "error": None,
    }


def request_fsm_transition(
    target: str,
    expected_fsm_id: int,
    operator_confirmed_stable: bool,
) -> dict:
    if target not in DUET_FSM_TRANSITIONS:
        raise DuetControllerError("Choose one of the configured DUET handheld FSM transitions.")
    if (
        isinstance(expected_fsm_id, bool)
        or not isinstance(expected_fsm_id, int)
        or expected_fsm_id not in DUET_FSM_STATES.values()
    ):
        raise DuetControllerError("Refresh the controller status before requesting an FSM transition.")
    if operator_confirmed_stable is not True:
        raise DuetControllerError(
            "An onsite operator must confirm the robot is stable, the area is clear, and the emergency stop is reachable."
        )
    target_fsm_id = DUET_FSM_STATES[target]
    if expected_fsm_id not in DUET_FSM_TRANSITIONS[target]:
        source = next(
            name for name, state_id in DUET_FSM_STATES.items()
            if state_id == expected_fsm_id
        )
        raise DuetControllerError(
            f"The configured DUET state machine does not allow {source} -> {target}."
        )
    if target != "passive":
        _require_hardware_acceptance()
    if _run_lock.locked():
        raise DuetControllerError("Stop the active DUET program before requesting an FSM transition.")

    status = _validate_controller_status(_gateway_request("STATUS"))
    if "fsm_control" not in status.get("capabilities", []):
        raise DuetControllerError(
            "The installed DUET controller does not expose teacher FSM controls; rebuild and restart the controller."
        )
    if (
        status.get("connected") is not True
        or status.get("ready") is not True
        or status.get("control_lease") is not True
        or status.get("lowcmd_owner") != "duet"
    ):
        raise DuetControllerError("Connect the ready DUET controller before requesting an FSM transition.")
    if status.get("current_fsm_id") != expected_fsm_id:
        raise DuetControllerError("The DUET FSM changed; refresh its status before trying again.")
    if status.get("motion_active") is True or status.get("external_arm_active") is True:
        raise DuetControllerError(
            "Stop active DUET motion and wait for external arm control to end before changing the FSM."
        )
    if target == "velocity" and status.get("current_fsm_age_ms", 0) < 3000:
        raise DuetControllerError(
            "Wait at least 3 seconds for FixStand's configured posture interpolation to finish before entering Velocity."
        )

    result = _validate_controller_status(
        _gateway_request(f"FSM_TRANSITION {expected_fsm_id} {target_fsm_id}")
    )
    return {
        "status": "accepted",
        "sourceFsmId": expected_fsm_id,
        "targetFsmId": target_fsm_id,
        "target": target,
        "physicalTransitionVerified": False,
        "currentFsmId": result.get("current_fsm_id"),
    }


def controller_owns_motion() -> tuple[bool, str | None]:
    status = controller_status()
    if status["motionOwner"] == "unknown":
        return True, f"DUET ownership could not be verified: {status['error']}"
    return status["motionOwner"] == "duet", None


def _wait_for_arm_target(target: list[float], timeout_s: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout_s
    latest_status: dict | None = None
    while time.monotonic() < deadline:
        latest_status = _validate_controller_status(_gateway_request("STATUS"))
        if latest_status.get("external_arm_active") is True:
            raise DuetControllerError(
                "Measured arm reset cannot be confirmed while an external rt/arm_targets stream is active."
            )
        measured = latest_status.get("measured_joints")
        if isinstance(measured, list) and len(measured) == 10:
            maximum_error = max(abs(float(actual) - expected) for actual, expected in zip(measured, target))
            if maximum_error <= 0.12:
                return {
                    "status": latest_status,
                    "maximum_error_rad": maximum_error,
                }
        time.sleep(0.1)
    raise DuetControllerError(
        "DUET did not report measured arm joints within 0.12 rad of the requested target before timeout."
    )


def _stop_gateway_command() -> dict:
    status = _validate_controller_status(_gateway_request("STOP"))
    if status.get("motion_active") is not False:
        raise DuetControllerError("DUET gateway did not confirm an inactive velocity command after STOP.")
    if "arm_pose" in status["capabilities"] and status.get("arm_pose_active") is not False:
        raise DuetControllerError("DUET gateway did not confirm that the arm-pose lease ended after STOP.")
    if "arm_targets" in status["capabilities"] and status.get("arm_targets_active") is not False:
        raise DuetControllerError("DUET gateway did not confirm that the arm-target lease ended after STOP.")
    if "arm_targets" in status["capabilities"]:
        status = _validate_controller_status(_gateway_request("RESET_ARMS"))
        if (
            status.get("motion_active") is not False
            or status.get("arm_targets_active") is not False
            or "arm_pose" in status["capabilities"] and status.get("arm_pose_active") is not False
        ):
            raise DuetControllerError("DUET gateway did not confirm the arms returned to carry/default after STOP.")
        if "arm_feedback" in status["capabilities"]:
            status = _wait_for_arm_target(DUET_ARM_POSE_TARGETS["carry"])["status"]
    return status


def _stop_gateway_leases() -> dict:
    status = _validate_controller_status(_gateway_request("STOP"))
    if (
        status.get("motion_active") is not False
        or "arm_pose" in status["capabilities"] and status.get("arm_pose_active") is not False
        or "arm_targets" in status["capabilities"] and status.get("arm_targets_active") is not False
    ):
        raise DuetControllerError("DUET gateway did not confirm that all active motion and arm leases ended.")
    return status


def connect_controller() -> dict:
    result = _gateway_request("ACQUIRE")
    _validate_controller_status(result)
    if (
        result.get("connected") is not True
        or result.get("ready") is not True
        or result.get("control_lease") is not True
        or result.get("lowcmd_owner") != "duet"
    ):
        raise DuetControllerError("DUET controller did not confirm readiness and an acquired control lease.")
    return {
        "status": "connected",
        "connected": True,
        "ready": True,
        "controlLease": True,
        "motionOwner": "duet",
        "motionActive": result.get("motion_active") is True,
        "armPoseActive": result.get("arm_pose_active") is True,
        "armTargetsActive": result.get("arm_targets_active") is True,
        "measuredJoints": result.get("measured_joints"),
        "fsmControlAvailable": "fsm_control" in result.get("capabilities", []),
        "currentFsmId": result.get("current_fsm_id"),
        "currentFsmAgeMs": result.get("current_fsm_age_ms"),
        "programActive": _run_lock.locked(),
        "robotModel": result.get("robot_model"),
        "policyId": result.get("policy_id"),
        "gatewayBuildId": result.get("gateway_build_id"),
        "capabilities": result.get("capabilities", []),
        "error": None,
    }


def execute_program(
    code: str,
    *,
    commissioning: bool = False,
    safe_mode: bool = False,
    safe_mode_stop_margin_m: float = SAFE_MODE_STOP_MARGIN_METERS,
) -> dict:
    commands = parse_duet_program(code)
    slew_limits: VelocitySlewLimits | None = None
    if commissioning:
        _require_commissioning_enabled()
    else:
        _require_hardware_acceptance()
    if safe_mode:
        if (
            isinstance(safe_mode_stop_margin_m, bool)
            or not isinstance(safe_mode_stop_margin_m, (int, float))
            or not math.isfinite(float(safe_mode_stop_margin_m))
            or not 0 < float(safe_mode_stop_margin_m) <= 5
        ):
            raise DuetControllerError("Safe Mode stop margin is invalid.")
        _validate_safe_mode_commands(commands)
    with _run_state_lock:
        if not _run_lock.acquire(blocking=False):
            raise DuetControllerError("A DUET program is already running.")
        _stop_requested.clear()
    program_id = str(uuid.uuid4())
    executed = 0
    try:
        status = _validate_controller_status(_gateway_request("STATUS"))
        if (
            status.get("connected") is not True
            or status.get("ready") is not True
            or status.get("control_lease") is not True
            or status.get("lowcmd_owner") != "duet"
        ):
            raise DuetControllerError("DUET controller must be ready and connected before running a program.")
        def all_commands(sequence: list[dict]):
            for item in sequence:
                yield item
                if item.get("type") == "distance_condition":
                    yield from all_commands(item["then"])
                    yield from all_commands(item["else"])

        program_commands = list(all_commands(commands))
        requires_arm_pose = any(
            command.get("type") == "arm_pose"
            or command.get("type") == "concurrent"
            and any(item.get("type") == "arm_pose" for item in command.get("arm_commands", []))
            for command in program_commands
        )
        if requires_arm_pose and "arm_pose" not in status["capabilities"]:
            raise DuetControllerError("The DUET controller has not enabled its separately accepted arm-pose capability.")
        if any(
            command.get("type") in {
                "arm_target", "arm_target_hold", "arm_trajectory", "move_and_arm", "reset_arms"
            }
            or any(item.get("type") in {"arm_target", "arm_target_hold"} for item in command.get("arm_commands", []))
            for command in program_commands
        ) and "arm_targets" not in status["capabilities"]:
            raise DuetControllerError(
                "The installed DUET gateway does not advertise the required bounded arm-target capability."
            )

        active_arm_command: dict | None = None
        auto_return_deadline: float | None = None
        current_base_velocity = (0.0, 0.0, 0.0)

        def send_slewed_move(
            target: tuple[float, float, float],
            elapsed_seconds: float,
        ) -> dict:
            nonlocal current_base_velocity, slew_limits
            if slew_limits is None:
                try:
                    slew_limits = configured_velocity_slew_limits()
                except ValueError as error:
                    raise DuetControllerError(f"Invalid G1 velocity slew configuration: {error}") from error
            current_base_velocity = slew_velocity(
                current_base_velocity,
                target,
                min(COMMAND_REFRESH_SECONDS, elapsed_seconds),
                slew_limits,
            )
            request = (
                f"MOVE {current_base_velocity[0]:.6f} {current_base_velocity[1]:.6f} "
                f"{current_base_velocity[2]:.6f} {COMMAND_LEASE_MS}"
            )
            return _validate_controller_status(_gateway_request(request))

        def send_arm_command(arm_command: dict, lease_ms: int | None = None) -> dict:
            if arm_command.get("type") == "arm_pose":
                pose_lease_ms = lease_ms or int(arm_command["duration_s"] * 1000)
                request = f"ARM_POSE {arm_command['pose']} {pose_lease_ms}"
                active_field = "arm_pose_active"
            else:
                target = arm_command.get("target")
                if not isinstance(target, list) or len(target) != 10:
                    raise DuetControllerError("DUET arm target must contain exactly ten validated joint positions.")
                target_lease_ms = lease_ms or COMMAND_LEASE_MS
                request = f"ARM_TARGETS {target_lease_ms} " + " ".join(f"{value:.6f}" for value in target)
                active_field = "arm_targets_active"
            result = _validate_controller_status(_gateway_request(request))
            if (
                result.get("control_lease") is not True
                or result.get("ready") is not True
                or active_field not in result
                or result.get(active_field) is not True
                or result.get("external_arm_active") is True
            ):
                raise DuetControllerError(
                    f"DUET gateway did not confirm the requested {active_field.replace('_active', '').replace('_', ' ')} lease without an external arm stream."
                )
            return result

        def refresh_arm_command() -> None:
            if active_arm_command is not None and active_arm_command.get("type") != "arm_pose":
                send_arm_command(active_arm_command)

        def wait_with_arm_refresh(duration_s: float) -> str | None:
            deadline = time.monotonic() + duration_s
            while time.monotonic() < deadline:
                if _stop_requested.is_set():
                    return "teacher_stop"
                if auto_return_deadline is not None and time.monotonic() >= auto_return_deadline:
                    reset_arms()
                if safe_mode and active_arm_command is not None:
                    reason = active_safe_mode_block_reason(0.0, 0.0, 0.0, True)
                    if reason:
                        stop_active_safe_mode_command(reason, active_arm_command.get("type", "arm"))
                        return "safe_mode"
                if active_arm_command is not None:
                    arm_status = _validate_controller_status(_gateway_request("STATUS"))
                    if arm_status.get("external_arm_active") is True:
                        raise DuetControllerError(
                            "An external rt/arm_targets stream became active during the DUET arm command."
                        )
                    active_field = (
                        "arm_pose_active"
                        if active_arm_command.get("type") == "arm_pose"
                        else "arm_targets_active"
                    )
                    if arm_status.get(active_field) is not True:
                        raise DuetControllerError(
                            f"DUET gateway lost the active {active_field.replace('_active', '').replace('_', ' ')} lease."
                        )
                refresh_arm_command()
                remaining = deadline - time.monotonic()
                if remaining > 0 and _stop_requested.wait(min(COMMAND_REFRESH_SECONDS, remaining)):
                    return "teacher_stop"
            return None

        arm_telemetry: list[dict] = []

        def capture_arm_measurement(arm_command: dict) -> None:
            if "arm_feedback" not in status["capabilities"]:
                return
            measured_status = _validate_controller_status(_gateway_request("STATUS"))
            measured = measured_status["measured_joints"]
            target = arm_command.get("target")
            if target is None:
                target = DUET_ARM_POSE_TARGETS[arm_command["pose"]]
            max_error = max(abs(float(actual) - expected) for actual, expected in zip(measured, target))
            arm_telemetry.append({
                "pose": arm_command.get("pose"),
                "target": target,
                "measured": measured,
                "maximumErrorRad": max_error,
                "leftMaximumErrorRad": max(
                    abs(float(actual) - expected) for actual, expected in zip(measured[:5], target[:5])
                ),
                "rightMaximumErrorRad": max(
                    abs(float(actual) - expected) for actual, expected in zip(measured[5:], target[5:])
                ),
            })

        def reset_arms() -> dict:
            nonlocal active_arm_command, auto_return_deadline
            if active_arm_command is not None and active_arm_command.get("until_reset") is True:
                capture_arm_measurement(active_arm_command)
            result = _validate_controller_status(_gateway_request("RESET_ARMS"))
            if result.get("arm_targets_active") is True or result.get("arm_pose_active") is True:
                raise DuetControllerError("DUET gateway did not confirm that the arms reset to carry/default.")
            if "arm_feedback" in result["capabilities"]:
                result = _wait_for_arm_target(DUET_ARM_POSE_TARGETS["carry"])["status"]
            active_arm_command = None
            auto_return_deadline = None
            return result

        conditions_evaluated: list[dict] = []
        safety_interventions: list[dict] = []
        pending_commands = list(reversed(commands))

        def safe_mode_arm_block_reason() -> str | None:
            for sector, sample_reader in (
                ("front", get_front_distance_sample),
                ("rear", get_rear_distance_sample),
            ):
                try:
                    sample = sample_reader()
                    if obstacle_within_margin(sample, float(safe_mode_stop_margin_m)):
                        distance = sample.get("distance_m")
                        return (
                            f"{sector} obstacle is within the "
                            f"{float(safe_mode_stop_margin_m):.2f} m Safe Mode margin "
                            f"({distance:.2f} m)."
                        )
                except DistanceSensorError as error:
                    return f"{sector} obstacle sensing is unavailable: {error}"
            try:
                obstacle = registered_arm_obstacle(current_navigation_safety_snapshot())
            except DistanceSensorError as error:
                return f"Registered arm-envelope sensing is unavailable: {error}"
            if obstacle:
                return obstacle["reason"]
            return None

        def safe_mode_movement_block_reason(
            vx_mps: float,
            vy_mps: float,
            yaw_rate_rps: float,
            horizon_s: float = 0.2,
        ) -> str | None:
            if abs(vx_mps) > 0.001:
                sector = "front" if vx_mps > 0 else "rear"
                sample_reader = get_front_distance_sample if vx_mps > 0 else get_rear_distance_sample
                try:
                    sample = sample_reader()
                    if obstacle_within_margin(sample, float(safe_mode_stop_margin_m)):
                        distance = sample.get("distance_m")
                        return (
                            f"{sector} clearance {distance:.2f} m reached the "
                            f"{float(safe_mode_stop_margin_m):.2f} m stop margin."
                        )
                except DistanceSensorError as error:
                    raise DuetControllerError(
                        f"Safe Mode {sector} sensing failed during base movement: {error}"
                    ) from error
            try:
                obstacle = registered_base_obstacle(
                    current_navigation_safety_snapshot(),
                    vx_mps,
                    vy_mps,
                    yaw_rate_rps,
                    horizon_s,
                    float(safe_mode_stop_margin_m),
                )
            except DistanceSensorError as error:
                raise DuetControllerError(
                    f"Safe Mode registered swept-path sensing failed: {error}"
                ) from error
            if obstacle:
                return obstacle["reason"]
            return None

        def stop_active_safe_mode_command(reason: str, command_type: str) -> None:
            nonlocal active_arm_command, current_base_velocity
            _stop_gateway_leases()
            active_arm_command = None
            current_base_velocity = (0.0, 0.0, 0.0)
            intervention = {
                "command": command_type,
                "status": "stopped",
                "reason": reason,
                "physicalStopVerified": False,
            }
            safety_interventions.append(intervention)

        def active_safe_mode_block_reason(
            vx_mps: float,
            vy_mps: float,
            yaw_rate_rps: float,
            arm_active: bool,
        ) -> str | None:
            if arm_active:
                arm_reason = safe_mode_arm_block_reason()
                if arm_reason:
                    return arm_reason
            return safe_mode_movement_block_reason(vx_mps, vy_mps, yaw_rate_rps)

        while pending_commands:
            if auto_return_deadline is not None and time.monotonic() >= auto_return_deadline:
                reset_arms()
            command = pending_commands.pop()
            if _stop_requested.is_set():
                break
            next_command = pending_commands[-1] if pending_commands else None
            command_arm_commands = _safe_mode_arm_commands(command)
            if safe_mode and command_arm_commands:
                arm_block_reason = safe_mode_arm_block_reason()
                if arm_block_reason:
                    safety_interventions.append({
                        "command": command["type"],
                        "status": "skipped",
                        "reason": arm_block_reason,
                    })
                    if command["type"] == "concurrent":
                        command = command["movement"]
                    elif command["type"] == "move_and_arm":
                        command = {
                            "type": "move",
                            "vx_mps": command["vx_mps"],
                            "vy_mps": command["vy_mps"],
                            "yaw_rate_rps": command["yaw_rate_rps"],
                            "duration_s": command["duration_s"],
                        }
                    else:
                        executed += 1
                        continue
            if command["type"] == "distance_condition":
                sensor = command["sensor"]
                try:
                    sample = (
                        get_front_distance_sample()
                        if sensor == "front_distance_m"
                        else get_rear_distance_sample()
                    )
                    selected_then = _distance_condition_result(
                        sample,
                        command["operator"],
                        command["threshold"],
                    )
                except DistanceSensorError as error:
                    raise DuetControllerError(
                        f"DUET distance condition aborted safely: {error}. A controller stop was requested."
                    ) from error
                decision = {
                    "sensor": sensor,
                    "operator": command["operator"],
                    "threshold_m": command["threshold"],
                    "distance_m": sample["distance_m"],
                    "clear": bool(sample.get("clear")),
                    "max_range_m": sample.get("max_range_m", 40.0),
                    "age_ms": sample["age_ms"],
                    "branch": "then" if selected_then else "else",
                }
                conditions_evaluated.append(decision)
                pending_commands.extend(reversed(command["then"] if selected_then else command["else"]))
                executed += 1
                continue
            if command["type"] == "move":
                next_target_velocity = (
                    (
                        next_command["vx_mps"],
                        next_command["vy_mps"],
                        next_command["yaw_rate_rps"],
                    )
                    if next_command and next_command.get("type") == "move"
                    else None
                )
                continue_base_motion = (
                    next_target_velocity is not None
                    and active_arm_command is None
                    and not any(
                        current * target < 0
                        for current, target in zip(
                            (
                                command["vx_mps"],
                                command["vy_mps"],
                                command["yaw_rate_rps"],
                            ),
                            next_target_velocity,
                        )
                    )
                )
                deadline = time.monotonic() + command["duration_s"]
                previous_update = time.monotonic()
                safety_interrupted = False
                while True:
                    if _stop_requested.is_set():
                        break
                    if auto_return_deadline is not None and time.monotonic() >= auto_return_deadline:
                        reset_arms()
                    now = time.monotonic()
                    moving = now < deadline
                    if not moving and (
                        current_base_velocity == (0.0, 0.0, 0.0)
                        or continue_base_motion
                    ):
                        break
                    if safe_mode:
                        reason = active_safe_mode_block_reason(
                            command["vx_mps"] if moving else current_base_velocity[0],
                            command["vy_mps"] if moving else current_base_velocity[1],
                            command["yaw_rate_rps"] if moving else current_base_velocity[2],
                            active_arm_command is not None,
                        )
                        if reason:
                            stop_active_safe_mode_command(reason, command["type"])
                            safety_interrupted = True
                            break
                    target_velocity = (
                        (command["vx_mps"], command["vy_mps"], command["yaw_rate_rps"])
                        if moving else (0.0, 0.0, 0.0)
                    )
                    status = send_slewed_move(
                        target_velocity,
                        max(0.0, now - previous_update),
                    )
                    previous_update = now
                    if status.get("control_lease") is not True or status.get("ready") is not True:
                        raise DuetControllerError("DUET control lease or controller readiness was lost during motion.")
                    expected_motion = any(
                        abs(value) > 0.001
                        for value in current_base_velocity
                    )
                    if status.get("motion_active") is not expected_motion:
                        raise DuetControllerError(
                            "DUET gateway did not confirm the requested base velocity state."
                        )
                    refresh_arm_command()
                    remaining = deadline - now if moving else COMMAND_REFRESH_SECONDS
                    if remaining > 0 and _stop_requested.wait(min(COMMAND_REFRESH_SECONDS, remaining)):
                        break
                if safety_interrupted:
                    continue
                if not continue_base_motion:
                    if active_arm_command and active_arm_command.get("type") != "arm_pose":
                        _validate_controller_status(_gateway_request(f"MOVE 0 0 0 {COMMAND_LEASE_MS}"))
                        refresh_arm_command()
                    else:
                        _stop_gateway_command()
                if _stop_requested.is_set():
                    break
            elif command["type"] == "concurrent":
                movement = command["movement"]
                arm_commands = command["arm_commands"]
                if not arm_commands:
                    raise DuetControllerError("DUET concurrent action has no validated arm commands.")

                started_at = time.monotonic()
                move_deadline = started_at + movement["duration_s"]
                previous_update = started_at
                persistent_hold = any(
                    item.get("type") == "arm_target_hold" and item.get("until_reset")
                    for item in arm_commands
                )
                arm_durations = [item.get("duration_s") or 0 for item in arm_commands]
                arm_deadline = started_at + sum(arm_durations)
                if persistent_hold:
                    arm_deadline = move_deadline
                first_arm = arm_commands[0]
                active_arm_command = first_arm
                status = send_arm_command(first_arm)

                pose_index = 0
                next_pose_at = started_at + arm_durations[0]
                safety_interrupted = False
                while True:
                    now = time.monotonic()
                    moving = now < move_deadline
                    if now >= max(move_deadline, arm_deadline) and current_base_velocity == (0.0, 0.0, 0.0):
                        break
                    if _stop_requested.is_set():
                        _stop_gateway_command()
                        break
                    if safe_mode:
                        reason = active_safe_mode_block_reason(
                            movement["vx_mps"],
                            movement["vy_mps"],
                            movement["yaw_rate_rps"],
                            True,
                        )
                        if reason:
                            stop_active_safe_mode_command(reason, command["type"])
                            safety_interrupted = True
                            break

                    while pose_index + 1 < len(arm_commands) and now >= next_pose_at:
                        pose_index += 1
                        next_arm = arm_commands[pose_index]
                        active_arm_command = next_arm
                        status = send_arm_command(next_arm)
                        next_pose_at += arm_durations[pose_index]

                    target_velocity = (
                        (movement["vx_mps"], movement["vy_mps"], movement["yaw_rate_rps"])
                        if moving else (0.0, 0.0, 0.0)
                    )
                    status = send_slewed_move(
                        target_velocity,
                        max(0.0, now - previous_update),
                    )
                    previous_update = now
                    if status.get("control_lease") is not True or status.get("ready") is not True:
                        raise DuetControllerError(
                            "DUET control lease or controller readiness was lost during concurrent execution."
                        )
                    if now < arm_deadline:
                        refresh_arm_command()
                    expected_motion = any(
                        abs(value) > 0.001
                        for value in current_base_velocity
                    )
                    if status.get("motion_active") is not expected_motion:
                        expectation = "active" if expected_motion else "inactive"
                        raise DuetControllerError(
                            f"DUET gateway did not confirm {expectation} base motion during concurrent execution."
                        )
                    arm_active = now < arm_deadline
                    active_status_field = (
                        "arm_targets_active"
                        if active_arm_command and active_arm_command.get("type") != "arm_pose"
                        else "arm_pose_active"
                    )
                    if status.get(active_status_field) is not arm_active:
                        expectation = "active" if arm_active else "inactive"
                        raise DuetControllerError(
                            f"DUET gateway did not confirm the arm lease was {expectation} during concurrent execution."
                        )

                    now = time.monotonic()
                    deadline = max(move_deadline, arm_deadline)
                    next_deadline = (
                        min(deadline, now + COMMAND_REFRESH_SECONDS)
                        if now < deadline
                        else now + COMMAND_REFRESH_SECONDS
                    )
                    if now < move_deadline:
                        next_deadline = min(next_deadline, move_deadline)
                    if pose_index + 1 < len(arm_commands) and arm_durations[pose_index + 1] > 0:
                        next_deadline = min(next_deadline, next_pose_at)
                    remaining = next_deadline - now
                    if remaining > 0 and _stop_requested.wait(remaining):
                        _stop_gateway_command()
                        break
                if safety_interrupted:
                    continue
                else:
                    if persistent_hold:
                        status = _validate_controller_status(_gateway_request(
                            f"MOVE 0 0 0 {COMMAND_LEASE_MS}"
                        ))
                        if (
                            status.get("motion_active") is not False
                            or status.get("arm_targets_active") is not True
                        ):
                            raise DuetControllerError(
                                "DUET gateway did not confirm stopped locomotion while retaining the until-reset arm pose."
                            )
                    elif any(item.get("type") in {"arm_target", "arm_target_hold"} for item in arm_commands):
                        reset_arms()
                    else:
                        _stop_gateway_command()
                if _stop_requested.is_set():
                    break
            elif command["type"] == "move_and_arm":
                arm_command = {
                    "type": "arm_target",
                    "pose": command["pose"],
                    "target": DUET_ARM_POSE_TARGETS[command["pose"]],
                    "duration_s": command["arm_duration_s"],
                }
                active_arm_command = arm_command
                started_at = time.monotonic()
                move_deadline = started_at + command["duration_s"]
                arm_deadline = started_at + command["arm_duration_s"]
                send_arm_command(arm_command)

                previous_update = started_at
                safety_interrupted = False
                while True:
                    if _stop_requested.is_set():
                        break
                    now = time.monotonic()
                    moving = now < move_deadline
                    if not moving and current_base_velocity == (0.0, 0.0, 0.0):
                        break
                    if safe_mode:
                        reason = active_safe_mode_block_reason(
                            command["vx_mps"] if moving else current_base_velocity[0],
                            command["vy_mps"] if moving else current_base_velocity[1],
                            command["yaw_rate_rps"] if moving else current_base_velocity[2],
                            True,
                        )
                        if reason:
                            stop_active_safe_mode_command(reason, command["type"])
                            safety_interrupted = True
                            break
                    target_velocity = (
                        (command["vx_mps"], command["vy_mps"], command["yaw_rate_rps"])
                        if moving else (0.0, 0.0, 0.0)
                    )
                    status = send_slewed_move(
                        target_velocity,
                        max(0.0, now - previous_update),
                    )
                    previous_update = now
                    if status.get("control_lease") is not True or status.get("ready") is not True:
                        raise DuetControllerError("DUET control lease or controller readiness was lost during concurrent motion.")
                    expected_motion = any(abs(value) > 0.001 for value in current_base_velocity)
                    if status.get("motion_active") is not expected_motion:
                        raise DuetControllerError("DUET gateway did not confirm the requested concurrent base velocity.")
                    if status.get("arm_targets_active") is not True:
                        raise DuetControllerError("DUET arm-target lease ended before concurrent movement completed.")
                    if status.get("external_arm_active") is True:
                        raise DuetControllerError("An external rt/arm_targets stream became active during concurrent movement.")
                    refresh_arm_command()
                    remaining = move_deadline - now if moving else COMMAND_REFRESH_SECONDS
                    if remaining > 0 and _stop_requested.wait(min(COMMAND_REFRESH_SECONDS, remaining)):
                        break
                if safety_interrupted:
                    continue
                if _stop_requested.is_set():
                    break

                status = _validate_controller_status(
                    _gateway_request(f"MOVE 0 0 0 {COMMAND_LEASE_MS}")
                )
                if (
                    status.get("control_lease") is not True
                    or status.get("ready") is not True
                    or status.get("motion_active") is not False
                    or status.get("arm_targets_active") is not True
                    or status.get("external_arm_active") is True
                ):
                    raise DuetControllerError(
                        "DUET gateway did not confirm stopped locomotion while retaining the arm-target lease."
                    )
                refresh_arm_command()

                while time.monotonic() < arm_deadline:
                    if _stop_requested.is_set():
                        break
                    if safe_mode:
                        reason = active_safe_mode_block_reason(0.0, 0.0, 0.0, True)
                        if reason:
                            stop_active_safe_mode_command(reason, command["type"])
                            safety_interrupted = True
                            break
                    status = _validate_controller_status(_gateway_request(
                        f"MOVE 0 0 0 {COMMAND_LEASE_MS}"
                    ))
                    if (
                        status.get("control_lease") is not True
                        or status.get("ready") is not True
                        or status.get("motion_active") is not False
                        or status.get("arm_targets_active") is not True
                        or status.get("external_arm_active") is True
                    ):
                        raise DuetControllerError(
                            "DUET gateway lost zero base velocity or the arm-target lease during concurrent execution."
                        )
                    refresh_arm_command()
                    remaining = arm_deadline - time.monotonic()
                    if remaining > 0 and _stop_requested.wait(min(COMMAND_REFRESH_SECONDS, remaining)):
                        break
                if safety_interrupted:
                    continue
                if _stop_requested.is_set():
                    break
                _validate_controller_status(_gateway_request(
                    f"MOVE 0 0 0 {COMMAND_LEASE_MS}"
                ))
                capture_arm_measurement(arm_command)
                reset_arms()
            elif command["type"] == "wait":
                wait_result = wait_with_arm_refresh(command["duration_s"])
                if wait_result == "safe_mode":
                    continue
                if wait_result:
                    break
            elif command["type"] == "arm_trajectory":
                safety_interrupted = False
                for arm_command in command["arm_commands"]:
                    if safe_mode:
                        reason = safe_mode_arm_block_reason()
                        if reason:
                            stop_active_safe_mode_command(reason, command["type"])
                            safety_interrupted = True
                            break
                    active_arm_command = arm_command
                    send_arm_command(arm_command)
                    wait_result = wait_with_arm_refresh(arm_command["duration_s"])
                    if wait_result == "safe_mode":
                        safety_interrupted = True
                        break
                    if wait_result:
                        break
                    capture_arm_measurement(arm_command)
                if (
                    not safety_interrupted
                    and not _stop_requested.is_set()
                    and command.get("return_to_carry")
                    and command["arm_commands"][-1].get("pose") != "carry"
                ):
                    auto_return_deadline = time.monotonic() + 20.0
                if safety_interrupted:
                    continue
                if _stop_requested.is_set():
                    break
            elif command["type"] == "arm_target_hold":
                active_arm_command = command
                send_arm_command(command)
                if not command["until_reset"]:
                    wait_result = wait_with_arm_refresh(command["duration_s"])
                    if wait_result == "safe_mode":
                        continue
                    if wait_result:
                        break
                if not command["until_reset"]:
                    capture_arm_measurement(command)
                if not command["until_reset"]:
                    reset_arms()
            elif command["type"] == "reset_arms":
                reset_arms()
            elif command["type"] == "arm_pose":
                duration_ms = int(command["duration_s"] * 1000)
                status = send_arm_command(command, duration_ms)
                if (
                    status.get("control_lease") is not True
                    or status.get("ready") is not True
                    or "arm_pose" not in status["capabilities"]
                    or status.get("arm_pose_active") is not True
                ):
                    raise DuetControllerError(
                        "DUET gateway did not confirm the requested arm pose, acceptance gate, and active lease."
                    )
                active_arm_command = command
                wait_result = wait_with_arm_refresh(command["duration_s"])
                if wait_result == "safe_mode":
                    continue
                if wait_result:
                    break
                if "arm_feedback" in status["capabilities"]:
                    pose_status = _validate_controller_status(_gateway_request("STATUS"))
                    measured = pose_status["measured_joints"]
                    target = DUET_ARM_POSE_TARGETS[command["pose"]]
                    arm_telemetry.append({
                        "pose": command["pose"],
                        "target": target,
                        "measured": measured,
                        "maximumErrorRad": max(
                            abs(float(actual) - expected) for actual, expected in zip(measured, target)
                        ),
                        "leftMaximumErrorRad": max(
                            abs(float(actual) - expected) for actual, expected in zip(measured[:5], target[:5])
                        ),
                        "rightMaximumErrorRad": max(
                            abs(float(actual) - expected) for actual, expected in zip(measured[5:], target[5:])
                        ),
                    })
                active_arm_command = None
            elif command["type"] == "stop":
                _stop_requested.set()
                _stop_gateway_command()
                active_arm_command = None
                break
            executed += 1
        if (
            active_arm_command is not None
            and auto_return_deadline is not None
            and not _stop_requested.is_set()
        ):
            wait_result = wait_with_arm_refresh(max(0.0, auto_return_deadline - time.monotonic()))
            if wait_result == "teacher_stop":
                _stop_gateway_command()
                active_arm_command = None
        if active_arm_command is not None:
            if _stop_requested.is_set() or active_arm_command.get("type") == "arm_pose":
                _stop_gateway_command()
            else:
                reset_arms()
        response = {
            "status": "stopped" if _stop_requested.is_set() else "completed",
            "programId": program_id,
            "commandsExecuted": executed,
            "physicalMovementVerified": False,
            "conditionsEvaluated": conditions_evaluated,
            "armTelemetry": arm_telemetry,
        }
        if safety_interventions:
            response["safetyInterventions"] = safety_interventions
        return response
    except DuetControllerError as error:
        try:
            if safe_mode:
                _stop_gateway_leases()
            else:
                _stop_gateway_command()
        except DuetControllerError as stop_error:
            raise DuetControllerError(
                f"{error} A stop could not be confirmed: {stop_error}"
            ) from stop_error
        raise
    finally:
        _run_lock.release()


def stop_controller() -> dict:
    with _run_state_lock:
        _stop_requested.set()
        if not _run_lock.acquire(timeout=5):
            raise DuetControllerError("Could not confirm that the active DUET program stopped.")
        try:
            status = _stop_gateway_command()
        finally:
            _run_lock.release()
    return {
        "status": "stopped",
        "connected": status.get("connected"),
        "ready": status.get("ready"),
        "controlLease": status.get("control_lease"),
        "motionOwner": status.get("lowcmd_owner"),
        "motionActive": status.get("motion_active"),
        "zeroCommandConfirmed": True,
        "physicalStopVerified": False,
        "programActive": _run_lock.locked(),
        "warning": (
            "DUET confirmed zero velocity, ended active arm leases, and requested the carry/default arm reset; "
            "physical immobility or pose attainment is not verified. "
            "The controller still owns rt/lowcmd until its process is stopped."
        ),
    }


def disconnect_controller() -> dict:
    with _run_state_lock:
        _stop_requested.set()
        if not _run_lock.acquire(timeout=5):
            raise DuetControllerError("Could not confirm that the active DUET program stopped; control lease was not released.")
        try:
            _stop_gateway_command()
            result = _gateway_request("RELEASE")
            _validate_controller_status(result)
            if result.get("control_lease") is True or result.get("motion_active") is True:
                raise DuetControllerError("DUET controller did not confirm zero motion and release of the app control lease.")
        finally:
            _run_lock.release()
    return {
        "status": "released",
        "connected": result.get("connected"),
        "ready": result.get("ready"),
        "controlLease": result.get("control_lease"),
        "motionOwner": result.get("lowcmd_owner"),
        "programActive": _run_lock.locked(),
        "warning": (
            "The app control lease is released and a carry/default arm reset is requested; joystick input may resume in Velocity mode. "
            "Stop the DUET controller process before using the legacy SDK."
        ),
    }


def navigation_move(
    vx: float,
    yaw_rate: float,
    *,
    hardware_acceptance_verified: bool = False,
) -> dict:
    """Refresh a short DUET base-velocity lease for an owned Nav2 operation."""
    global _navigation_base_velocity, _navigation_velocity_updated_at
    if (
        not math.isfinite(vx)
        or not math.isfinite(yaw_rate)
        or abs(vx) > 0.20
        or abs(yaw_rate) > 0.30
    ):
        raise DuetControllerError("Navigation velocity exceeds the bounded DUET limits.")
    if not hardware_acceptance_verified:
        _require_hardware_acceptance()
    if _run_lock.locked():
        raise DuetControllerError("A DUET program owns locomotion.")
    with _navigation_command_lock:
        now = time.monotonic()
        elapsed = (
            COMMAND_REFRESH_SECONDS
            if _navigation_velocity_updated_at is None
            else min(
                COMMAND_REFRESH_SECONDS,
                max(0.0, now - _navigation_velocity_updated_at),
            )
        )
        try:
            target_velocity = slew_velocity(
                _navigation_base_velocity,
                (vx, 0.0, yaw_rate),
                elapsed,
                configured_velocity_slew_limits(),
            )
        except ValueError as error:
            raise DuetControllerError(f"Invalid G1 velocity slew configuration: {error}") from error
        status = _validate_controller_status(
            _gateway_request(
                f"MOVE {target_velocity[0]:.6f} {target_velocity[1]:.6f} "
                f"{target_velocity[2]:.6f} {COMMAND_LEASE_MS}"
            )
        )
        expected_motion = any(abs(value) > 0.001 for value in target_velocity)
        if (
            status.get("ready") is not True
            or status.get("control_lease") is not True
            or status.get("lowcmd_owner") != "duet"
            or status.get("motion_active") is not expected_motion
        ):
            raise DuetControllerError("DUET did not confirm the requested navigation velocity lease.")
        _navigation_base_velocity = target_velocity
        _navigation_velocity_updated_at = now
    return {"status": "accepted", "lease_ms": COMMAND_LEASE_MS}


def stop_navigation_motion() -> dict:
    """Issue DUET's existing STOP and confirm its leased motion is inactive."""
    global _navigation_base_velocity, _navigation_velocity_updated_at
    with _navigation_command_lock:
        status = _stop_gateway_leases()
        if (
            status.get("lowcmd_owner") != "duet"
            or status.get("motion_active") is not False
        ):
            raise DuetControllerError("DUET did not confirm stopped navigation motion while it owned lowcmd.")
        _navigation_base_velocity = (0.0, 0.0, 0.0)
        _navigation_velocity_updated_at = None
    return {"status": "stopped", "zero_velocity_confirmed": True}
