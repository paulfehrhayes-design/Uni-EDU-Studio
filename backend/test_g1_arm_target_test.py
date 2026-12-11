import threading
import unittest
import math
from unittest.mock import patch

from fastapi import HTTPException

try:
    from . import g1_robot
    from .g1_arm_sdk import ARM_MOTOR_INDICES, G1ArmSdkError
    from .ros.g1_joint_state import JOINT_MOTOR_INDICES
    from .server import RobotMotionRecordingSaveRequest
except ImportError:
    import g1_robot
    from g1_arm_sdk import ARM_MOTOR_INDICES, G1ArmSdkError
    from ros.g1_joint_state import JOINT_MOTOR_INDICES
    from server import RobotMotionRecordingSaveRequest


TARGET = [0.2, 0.3, 0.1, 0.9, 0.2, 0.2, -0.3, 0.1, 0.9, -0.2]


class FakeArmController:
    def __init__(self, move_error=None, release_error=None):
        self.move_error = move_error
        self.release_error = release_error
        self.released = False
        self.targets = []
        self.transition_durations = []
        self.trajectory_profiles = []
        self.held_targets = []
        self.hold_durations = []
        self.waist_targets = []
        self.held_waist_targets = []

    def move_to(
        self,
        target,
        stop_requested,
        duration_seconds=None,
        profile="smoothstep",
        on_tick=None,
        waist_yaw_rad=None,
    ):
        self.targets.append(tuple(target))
        self.waist_targets.append(waist_yaw_rad)
        self.transition_durations.append(duration_seconds)
        self.trajectory_profiles.append(profile)
        if self.move_error:
            raise self.move_error
        if on_tick:
            for _ in range(5):
                on_tick(target)
                g1_robot.time.sleep(0.004)
        return duration_seconds or 0.8

    def hold(self, target, duration, stop_requested, on_tick=None, waist_yaw_rad=None):
        self.held_targets.append(tuple(target))
        self.held_waist_targets.append(waist_yaw_rad)
        self.hold_durations.append(duration)
        steps = int(duration / 0.02)
        for _ in range(steps):
            if stop_requested():
                raise G1ArmSdkError("Legacy arm target test stopped by teacher.")
            if on_tick:
                on_tick()
            g1_robot.time.sleep(0.02)

    def release(self):
        self.released = True
        if self.release_error:
            raise self.release_error


class FakeClock:
    def __init__(self):
        self.now = 10.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def low_state(received_at, waist_yaw=0.0):
    motors = [{"index": index, "q": 0.0, "dq": 0.0, "tau_est": 0.0} for index in range(35)]
    motors[12]["q"] = waist_yaw
    arm_target_by_index = dict(zip(ARM_MOTOR_INDICES, TARGET))
    for index, position in arm_target_by_index.items():
        motors[index]["q"] = position
    return {
        "status": "available",
        "received_at": received_at,
        "age_ms": 10,
        "motor_count": 35,
        "motor_state": motors,
        "imu_state": {
            "rpy": [0.0, 0.0, 0.0],
            "gyroscope": [0.0, 0.0, 0.0],
            "accelerometer": [0.0, 0.0, 9.8],
        },
        "motor_joint_mapping": [
            {"joint_name": name, "motor_index": index}
            for name, index in JOINT_MOTOR_INDICES
        ],
    }


class LegacyArmTargetTestTests(unittest.TestCase):
    def _run_with_controller(
        self,
        controller,
        *,
        targets=None,
        hold_seconds=1.0,
        transition_seconds=None,
        hold_seconds_by_target=None,
        waist_yaw_rad_by_target=None,
        trajectory_profile="smoothstep",
        include_recording=True,
        state_factory=None,
        pose_provider=None,
    ):
        clock = FakeClock()
        samples = {"count": 0}
        g1_robot._clear_legacy_arm_hold()

        def read_state():
            samples["count"] += 1
            timestamp = f"2025-01-01T00:00:00.{samples['count']:06d}+00:00"
            return state_factory(timestamp) if state_factory else low_state(timestamp)

        with patch.object(g1_robot, "_client", object()), \
                patch.object(g1_robot, "_arm_sdk_controller", controller), \
                patch.object(g1_robot, "_run_lock", threading.Lock()), \
                patch.object(g1_robot, "robot_low_state", side_effect=read_state), \
                patch.object(g1_robot.time, "monotonic", side_effect=clock.monotonic), \
                patch.object(g1_robot.time, "sleep", side_effect=clock.sleep):
            return g1_robot.test_legacy_arm_targets(
                [TARGET] if targets is None else targets,
                hold_seconds=hold_seconds,
                transition_seconds=transition_seconds,
                hold_seconds_by_target=hold_seconds_by_target,
                waist_yaw_rad_by_target=waist_yaw_rad_by_target,
                trajectory_profile=trajectory_profile,
                include_recording=include_recording,
                confirm_robot_stationary=True,
                confirm_arm_area_clear=True,
                pose_provider=pose_provider,
            )

    def test_test_operation_returns_calibration_style_measured_json_and_requires_review(self):
        controller = FakeArmController()
        result = self._run_with_controller(controller)
        self.assertEqual(result["channel"], "rt/arm_sdk")
        self.assertTrue(result["passed_threshold"])
        self.assertTrue(result["teacher_review_required"])
        self.assertGreaterEqual(result["sample_count"], 5)
        recording = result["recording"]
        self.assertEqual(recording["controller_version"], "legacy")
        self.assertEqual(recording["capture_type"], "motion")
        self.assertEqual(len(recording["joint_names"]), 23)
        self.assertEqual(len(recording["frames"][0]["joints"]), 23)
        self.assertEqual(recording["frames"][0]["low_state"]["motor_count"], 35)
        self.assertGreaterEqual(recording["telemetry_quality"]["distinct_low_state_samples"], 5)
        self.assertLessEqual(recording["telemetry_quality"]["distinct_low_state_samples"], 10)
        self.assertGreater(recording["frames"][-1]["time"], recording["frames"][0]["time"])
        saved_recording_request = RobotMotionRecordingSaveRequest(**recording)
        self.assertEqual(saved_recording_request.frames[0].low_state.motor_count, 35)
        self.assertTrue(controller.released)

    def test_test_operation_can_export_existing_pose_and_lowstate_calibration_shape(self):
        controller = FakeArmController()
        pose_provider = lambda: {
            "frame_id": "odom",
            "base_frame": "base_link",
            "x": 0.0,
            "y": 0.0,
            "z": 0.8,
            "yaw_rad": 0.0,
            "timestamp": "2025-01-01T00:00:00Z",
            "age_ms": 10.0,
            "source": "tf2",
        }
        result = self._run_with_controller(controller, pose_provider=pose_provider)
        recording = result["recording"]
        self.assertEqual(recording["capture_type"], "position_calibration")
        self.assertEqual(recording["low_state_metadata"]["source"], "unitree_sdk2py:rt/lowstate")
        self.assertEqual(recording["calibration_readings"][0]["readings"]["frame_id"], "odom")
        saved_recording_request = RobotMotionRecordingSaveRequest(**recording)
        self.assertIsNone(saved_recording_request.frames[0].pose)
        self.assertEqual(controller.held_targets, [tuple(TARGET)])

    def test_test_operation_commands_and_records_waist_yaw(self):
        controller = FakeArmController()
        result = self._run_with_controller(
            controller,
            waist_yaw_rad_by_target=[0.3],
            state_factory=lambda timestamp: low_state(timestamp, waist_yaw=0.3),
        )

        self.assertEqual(controller.waist_targets, [0.3])
        self.assertEqual(controller.held_waist_targets, [0.3])
        self.assertTrue(result["passed_threshold"])
        self.assertEqual(result["waist_yaw_rad_by_target"], [0.3])
        self.assertEqual(result["target_results"][0]["waist_yaw_rad"], 0.3)
        self.assertEqual(result["p95_error_rad_by_joint"]["waist_yaw_joint"], 0.0)
        self.assertEqual(result["recording"]["requested_waist_yaw_rad_by_target"], [0.3])

    def test_workspace_test_returns_compact_evidence_without_a_large_raw_recording(self):
        result = self._run_with_controller(
            FakeArmController(),
            include_recording=False,
        )
        self.assertNotIn("recording", result)
        self.assertGreaterEqual(result["sample_count"], 5)
        self.assertTrue(result["passed_threshold"])
        self.assertEqual(result["telemetry_quality"]["failed_low_state_polls"], 0)

    def test_test_operation_keeps_sequence_targets_in_one_arm_sdk_session(self):
        controller = FakeArmController()
        result = self._run_with_controller(controller, targets=[TARGET, TARGET], hold_seconds=1.0)
        self.assertEqual(controller.targets, [tuple(TARGET), tuple(TARGET)])
        self.assertEqual(controller.held_targets, [tuple(TARGET), tuple(TARGET)])
        self.assertEqual(len(result["target_results"]), 2)
        self.assertEqual(result["sample_count"], sum(
            target_result["sample_count"]
            for target_result in result["target_results"]
        ))

    def test_test_operation_honors_slow_transition_and_per_target_hold_durations(self):
        controller = FakeArmController()
        result = self._run_with_controller(
            controller,
            targets=[TARGET, TARGET],
            transition_seconds=[2.5, 3.0],
            hold_seconds_by_target=[0.0, 0.4],
        )
        self.assertEqual(result["movement_duration_seconds"], 5.5)
        self.assertEqual(len(controller.held_targets), 2)

    def test_recorded_profile_captures_during_linear_motion_without_settling_holds(self):
        controller = FakeArmController()
        result = self._run_with_controller(
            controller,
            targets=[TARGET, TARGET],
            transition_seconds=[0.02, 0.024],
            hold_seconds_by_target=[0.0, 0.0],
            trajectory_profile="recorded_linear",
        )

        self.assertEqual(controller.trajectory_profiles, ["recorded_linear", "recorded_linear"])
        self.assertEqual(controller.held_targets, [])
        self.assertEqual(result["movement_duration_seconds"], 0.044)
        self.assertEqual(result["sample_count"], 10)
        self.assertEqual(
            [target_result["sample_count"] for target_result in result["target_results"]],
            [5, 5],
        )
        frame_times = [frame["time"] for frame in result["recording"]["frames"]]
        self.assertEqual(frame_times, sorted(frame_times))
        self.assertGreater(frame_times[-1], frame_times[0])

    def test_test_operation_holds_the_final_pose_then_releases_control(self):
        controller = FakeArmController()
        target = [position + 0.05 for position in TARGET]
        result = self._run_with_controller(
            controller,
            targets=[TARGET, target],
            transition_seconds=[1.0, 1.0],
            hold_seconds_by_target=[0.0, 2.0],
        )
        self.assertEqual(controller.targets, [tuple(TARGET), tuple(target)])
        self.assertEqual(controller.held_targets[-1], tuple(target))
        self.assertEqual(result["ending_behavior"], "release_in_final")
        self.assertTrue(controller.released)

    def test_test_operation_fails_the_p95_threshold_when_a_joint_is_out_of_tolerance(self):
        controller = FakeArmController()

        def inaccurate_state(received_at):
            state = low_state(received_at)
            state["motor_state"][ARM_MOTOR_INDICES[0]]["q"] += 0.11
            return state

        result = self._run_with_controller(controller, state_factory=inaccurate_state)
        self.assertFalse(result["passed_threshold"])
        self.assertGreater(result["p95_error_rad_by_joint"]["left_shoulder_pitch_joint"], 0.10)

    def test_test_operation_releases_control_after_failed_motion(self):
        controller = FakeArmController(
            move_error=G1ArmSdkError("motion failed"),
            release_error=G1ArmSdkError("release failed"),
        )
        with self.assertRaises(HTTPException) as raised:
            self._run_with_controller(controller)
        self.assertIn("Could not safely release", raised.exception.detail)
        self.assertTrue(controller.released)

    def test_test_operation_requires_teacher_confirmations_before_control(self):
        controller = FakeArmController()
        with patch.object(g1_robot, "_client", object()), \
                patch.object(g1_robot, "_arm_sdk_controller", controller), \
                patch.object(g1_robot, "_run_lock", threading.Lock()):
            with self.assertRaises(HTTPException) as raised:
                g1_robot.test_legacy_arm_target(TARGET)
        self.assertEqual(raised.exception.status_code, 400)
        self.assertFalse(controller.released)

    def test_approved_workspace_executor_holds_final_pose_then_releases(self):
        controller = FakeArmController()
        second_target = [position + 0.05 for position in TARGET]
        workspace = {
            "keyframes": [
                {"target_rad": TARGET, "transition_seconds": 1.0, "hold_seconds": 0.0},
                {"target_rad": second_target, "transition_seconds": 2.0, "hold_seconds": 3.0},
            ],
            "ending": {"behavior": "release_in_final"},
        }
        result = g1_robot.execute_approved_arm_workspace(workspace, controller)
        self.assertEqual(controller.transition_durations, [1.0, 2.0])
        self.assertEqual(controller.held_targets, [tuple(second_target)])
        self.assertEqual(controller.hold_durations, [3.0])
        self.assertEqual(result["movement_duration_seconds"], 3.0)
        self.assertTrue(controller.released)

    def test_test_operation_refuses_to_overlap_an_unreleased_named_arm_action(self):
        with patch.object(g1_robot, "_client", object()), \
                patch.object(g1_robot, "_arm_sdk_controller", None), \
                patch.object(g1_robot, "_legacy_arm_hold", ("held-action", math.inf)), \
                patch.object(g1_robot, "_run_lock", threading.Lock()):
            with self.assertRaises(HTTPException) as raised:
                g1_robot.test_legacy_arm_targets(
                    [TARGET],
                    confirm_robot_stationary=True,
                    confirm_arm_area_clear=True,
                )
        self.assertIn("has not confirmed release", raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
