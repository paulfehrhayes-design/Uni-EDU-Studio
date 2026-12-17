import json
import math
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException

try:
    from . import g1_robot
    from .g1_robot import CommandValidationError, parse_robot_program
except ImportError:
    import g1_robot
    from g1_robot import CommandValidationError, parse_robot_program
    from g1_robot import CommandValidationError, parse_robot_program


class G1RobotProgramTests(unittest.TestCase):
    def test_approved_workspace_executes_waist_with_pose_and_return(self):
        class FakeController:
            def __init__(self):
                self.waist_yaw = 0.0
                self.moves = []
                self.released = False

            def measured_arm_positions(self):
                return g1_robot.DEFAULT_ARM_POSE_RAD

            def measured_waist_yaw(self):
                return self.waist_yaw

            def move_to(
                self,
                target,
                stop,
                duration_seconds,
                profile="smoothstep",
                waist_yaw_rad=None,
            ):
                self.moves.append((tuple(target), duration_seconds, waist_yaw_rad))
                if waist_yaw_rad is not None:
                    self.waist_yaw = waist_yaw_rad
                return duration_seconds

            def release(self):
                self.released = True

        workspace = {
            "trajectory_profile": "smoothstep",
            "keyframes": [{
                "target_rad": list(g1_robot.DEFAULT_ARM_POSE_RAD),
                "waist_yaw_rad": 0.4,
                "transition_seconds": 0.2,
                "hold_seconds": 0,
            }],
            "return_transition_seconds": 0.2,
            "ending": {"behavior": "release_in_final"},
        }
        controller = FakeController()

        g1_robot.execute_approved_arm_workspace(
            workspace,
            controller,
            return_to_default=True,
        )

        self.assertEqual([move[2] for move in controller.moves], [0.4, 0.0])
        self.assertTrue(controller.released)

    def test_stop_robot_requests_program_cancellation_and_locomotion_stop(self):
        class FakeLocoClient:
            def __init__(self):
                self.stop_calls = 0

            def StopMove(self):
                self.stop_calls += 1
                return 0

        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        g1_robot._stop_requested.clear()
        try:
            result = g1_robot.stop_robot()
            self.assertEqual(client.stop_calls, 1)
            self.assertTrue(g1_robot._stop_requested.is_set())
            self.assertEqual(result, {
                "status": "stopping",
                "program_stop_requested": True,
                "locomotion_stop_requested": True,
                "physical_stop_verified": False,
            })
        finally:
            g1_robot._stop_requested.clear()
            g1_robot._client = original_client

    def test_stop_request_interrupts_low_level_arm_sequence_and_releases_control(self):
        stop_requested = g1_robot.threading.Event()
        target = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target[0] += 0.4
        workspace = {
            "keyframes": [{
                "target_rad": target,
                "transition_seconds": 0.2,
                "hold_seconds": 0,
            }],
            "ending": {"behavior": "release_in_final"},
        }

        class FakeController:
            def __init__(self):
                self.moves = []
                self.released = False

            def move_to(self, next_target, stop, duration_seconds):
                self.moves.append(tuple(next_target))
                stop_requested.set()
                return duration_seconds

            def release(self):
                self.released = True

        controller = FakeController()
        result = g1_robot.execute_approved_arm_workspace(
            workspace,
            controller,
            stop_requested.is_set,
        )
        self.assertEqual(controller.moves, [tuple(target)])
        self.assertEqual(result["cycle_count"], 0)
        self.assertTrue(controller.released)

    def test_legacy_mode_inputs_publish_handheld_bits_then_release_all_buttons(self):
        publisher_instances = []

        class FakePublisher:
            def __init__(self, topic, message_type):
                self.topic = topic
                self.message_type = message_type
                self.keys = []
                publisher_instances.append(self)

            def Init(self):
                pass

            def Write(self, message):
                self.keys.append(message.keys)

        class FakeMessage:
            def __init__(self):
                self.keys = 0

        package = types.ModuleType("unitree_sdk2py")
        core = types.ModuleType("unitree_sdk2py.core")
        channel = types.ModuleType("unitree_sdk2py.core.channel")
        channel.ChannelPublisher = FakePublisher
        core.channel = channel
        idl = types.ModuleType("unitree_sdk2py.idl")
        unitree_go = types.ModuleType("unitree_sdk2py.idl.unitree_go")
        msg = types.ModuleType("unitree_sdk2py.idl.unitree_go.msg")
        dds = types.ModuleType("unitree_sdk2py.idl.unitree_go.msg.dds_")
        dds.WirelessController_ = object
        default = types.ModuleType("unitree_sdk2py.idl.default")
        default.unitree_go_msg_dds__WirelessController_ = FakeMessage
        package.core = core
        package.idl = idl
        idl.unitree_go = unitree_go
        unitree_go.msg = msg
        msg.dds_ = dds
        idl.default = default
        modules = {
            "unitree_sdk2py": package,
            "unitree_sdk2py.core": core,
            "unitree_sdk2py.core.channel": channel,
            "unitree_sdk2py.idl": idl,
            "unitree_sdk2py.idl.default": default,
            "unitree_sdk2py.idl.unitree_go": unitree_go,
            "unitree_sdk2py.idl.unitree_go.msg": msg,
            "unitree_sdk2py.idl.unitree_go.msg.dds_": dds,
        }
        expected = {
            "zero_movement": (1 << 5) | (1 << 11),
            "damping": (1 << 5) | (1 << 9),
            "locked_standing": (1 << 5) | (1 << 12),
            "running": (1 << 4) | (1 << 8),
        }
        with patch.dict(sys.modules, modules), patch.object(g1_robot, "_client", object()), \
                patch.object(g1_robot.time, "sleep") as sleep:
            for mode, button_bits in expected.items():
                result = g1_robot.send_legacy_mode_input(mode, operator_confirmed_stable=True)
                self.assertEqual(result["status"], "input_sent")
                self.assertFalse(result["physical_state_verified"])
                self.assertEqual(publisher_instances[-1].topic, "rt/wirelesscontroller")
                self.assertEqual(
                    publisher_instances[-1].keys,
                    [button_bits] * g1_robot._WIRELESS_CONTROLLER_PULSE_FRAMES + [0],
                )
            self.assertEqual(sleep.call_count, len(expected) * g1_robot._WIRELESS_CONTROLLER_PULSE_FRAMES)

    def test_legacy_mode_input_rejects_unconfirmed_or_unknown_requests(self):
        with patch.object(g1_robot, "_client", object()):
            with self.assertRaisesRegex(HTTPException, "Confirm the robot is stable"):
                g1_robot.send_legacy_mode_input("zero_movement")
            with self.assertRaisesRegex(HTTPException, "not supported"):
                g1_robot.send_legacy_mode_input("unknown", operator_confirmed_stable=True)

    def test_published_arm_motion_command_accepts_only_a_literal_workspace_id(self):
        parsed = parse_robot_program('robot.arm_motion("arm-motion-id")')
        self.assertEqual(parsed, [{"method": "arm_motion", "workspace_id": "arm-motion-id"}])
        with self.assertRaisesRegex(CommandValidationError, "quoted string"):
            parse_robot_program("robot.arm_motion(workspace_id)")
        self.assertEqual(
            parse_robot_program(
                'robot.arm_motion("arm-motion-id")\nrobot.walk(1)'
            ),
            [
                {"method": "arm_motion", "workspace_id": "arm-motion-id"},
                {"method": "walk", "steps": 1},
            ],
        )

    def test_pose_and_gesture_commands_validate_types_speed_and_timed_context(self):
        self.assertEqual(
            parse_robot_program('robot.pose("pose-id", 2.5, 3)')[0],
            {
                "method": "pose",
                "workspace_id": "pose-id",
                "hold_seconds": 2.5,
                "speed_rad_s": 3.0,
            },
        )
        self.assertEqual(
            parse_robot_program('robot.gesture_for("gesture-id", 4, 30)')[0],
            {
                "method": "gesture_for",
                "workspace_id": "gesture-id",
                "run_for_seconds": 4.0,
                "speed_rad_s": 30.0,
            },
        )
        self.assertEqual(
            parse_robot_program('robot.gesture_for_finish("gesture-id", 4, 3)')[0],
            {
                "method": "gesture_for_finish",
                "workspace_id": "gesture-id",
                "finish_after_seconds": 4.0,
                "speed_rad_s": 3.0,
            },
        )
        self.assertEqual(
            parse_robot_program('robot.gesture("gesture-id", 3)')[0],
            {
                "method": "gesture",
                "workspace_id": "gesture-id",
                "cycles": 1,
                "speed_rad_s": 3.0,
            },
        )
        self.assertEqual(
            parse_robot_program('robot.gesture("gesture-id", 4, 3)')[0]["cycles"],
            4,
        )
        for cycles in (0, 1.5, 21):
            with self.subTest(cycles=cycles), self.assertRaisesRegex(
                CommandValidationError, "cycle count"
            ):
                parse_robot_program(f'robot.gesture("gesture-id", {cycles}, 3)')
        for method in ("gesture_while_stop", "gesture_while_finish"):
            with self.assertRaisesRegex(CommandValidationError, "inside with robot.concurrent"):
                parse_robot_program(f'robot.{method}("gesture-id", 3)')
            self.assertEqual(
                parse_robot_program(
                    "with robot.concurrent():\n"
                    f'    robot.{method}("gesture-id", 3)\n'
                    "    robot.walktime(1)"
                )[0]["branches"][0][0]["method"],
                method,
            )
        with self.assertRaisesRegex(CommandValidationError, "between"):
            parse_robot_program('robot.gesture("gesture-id", 30.01)')
        with self.assertRaisesRegex(CommandValidationError, "between"):
            parse_robot_program('robot.gesture("gesture-id", 0)')
        with self.assertRaisesRegex(CommandValidationError, "inside with robot.concurrent"):
            parse_robot_program('robot.pose_while("pose-id")')
        self.assertEqual(
            parse_robot_program(
                'with robot.concurrent():\n'
                '    robot.pose_while("pose-id")\n'
                '    robot.walktime(1)'
            )[0]["branches"][0][0]["method"],
            "pose_while",
        )
        with patch.object(g1_robot, "_client", object()):
            with self.assertRaisesRegex(HTTPException, "must be retested"):
                g1_robot.execute_robot_program(
                    'robot.pose("legacy-workspace", 1, 3)',
                    arm_motion_provider=lambda workspace_id: {
                        "id": workspace_id,
                        "keyframes": [{"target_rad": list(g1_robot.DEFAULT_ARM_POSE_RAD), "hold_seconds": 1}],
                        "transitions": [{"duration_seconds": 1}],
                    },
                )
            with self.assertRaisesRegex(HTTPException, "repeating cycle"):
                g1_robot.execute_robot_program(
                    'robot.gesture_for("old-gesture", 2, 3)',
                    arm_motion_provider=lambda workspace_id: {
                        "id": workspace_id,
                        "motion_type": "gesture",
                        "keyframes": [
                            {"target_rad": list(g1_robot.DEFAULT_ARM_POSE_RAD), "hold_seconds": 0},
                            {"target_rad": list(g1_robot.DEFAULT_ARM_POSE_RAD), "hold_seconds": 0},
                        ],
                        "return_transition_seconds": 1,
                        "lifecycle": {"test_evidence": {"gesture_cycle_tested": False}},
                    },
                )
            with self.assertRaisesRegex(HTTPException, "repeating cycle"):
                g1_robot.execute_robot_program(
                    'robot.gesture("old-gesture", 2, 3)',
                    arm_motion_provider=lambda workspace_id: {
                        "id": workspace_id,
                        "motion_type": "gesture",
                        "keyframes": [
                            {"target_rad": list(g1_robot.DEFAULT_ARM_POSE_RAD), "hold_seconds": 0},
                            {"target_rad": list(g1_robot.DEFAULT_ARM_POSE_RAD), "hold_seconds": 0},
                        ],
                        "return_transition_seconds": 1,
                        "lifecycle": {"test_evidence": {"gesture_cycle_tested": False}},
                    },
                )

    def test_explicit_concurrent_block_accepts_distinct_arm_and_locomotion_lanes(self):
        parsed = parse_robot_program(
            'with robot.concurrent():\n'
            '    robot.arm_motion("arm-motion-id")\n'
            '    robot.walktime(1.5)'
        )
        self.assertEqual(parsed[0]["type"], "concurrent")
        self.assertEqual(
            [
                [action["method"] for action in branch]
                for branch in parsed[0]["branches"]
            ],
            [["arm_motion"], ["walktime"]],
        )
        sequenced = parse_robot_program(
            'with robot.concurrent():\n'
            '    with robot.sequence():\n'
            '        robot.arm_action("clap")\n'
            '        robot.wait(1)\n'
            '    with robot.sequence():\n'
            '        robot.walktime(1.5)\n'
            '        robot.turn("left", 90)'
        )
        self.assertEqual(
            [
                [action["method"] for action in branch]
                for branch in sequenced[0]["branches"]
            ],
            [["arm_action", "wait"], ["walktime", "turn"]],
        )
        for code in (
            'with robot.concurrent():\n    robot.walk(1)\n    robot.turn("left", 90)',
            'with robot.concurrent():\n    robot.arm_action("clap")\n    robot.hold_arm("hands up", 1)',
            'with robot.concurrent():\n    robot.stand()\n    robot.walk(1)',
            'with robot.concurrent():\n    robot.walk(1)\n    robot.say("Hello", 1)\n    robot.wait(1)',
            'with robot.concurrent():\n'
            '    with robot.sequence():\n'
            '        robot.walk(1)\n'
            '        robot.turn("left", 90)\n'
            '    with robot.sequence():\n'
            '        robot.walktime(1)',
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_approved_arm_motion_runs_sequentially_with_locomotion(self):
        class FakeLocoClient:
            def SetVelocity(self, *args):
                return 0

            def StopMove(self):
                return 0

        class FakeController:
            def __init__(self):
                self.released = False

            def move_to(self, target, stop_requested, duration_seconds):
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                return None

            def release(self):
                self.released = True

        original_controller = g1_robot._arm_sdk_controller
        controller = FakeController()
        try:
            g1_robot._arm_sdk_controller = controller
            with patch.object(g1_robot, "_client", FakeLocoClient()), \
                    patch.object(g1_robot, "_require_locomotion_ready"), \
                    patch.object(g1_robot, "robot_low_state", return_value={"status": "available"}), \
                    patch.object(g1_robot, "_validate_arm_test_stationary_state"):
                result = g1_robot.execute_robot_program(
                    'robot.arm_motion("arm-motion-id")\nrobot.walk(1)',
                    arm_motion_provider=lambda workspace_id: {
                        "id": workspace_id,
                        "keyframes": [{
                            "target_rad": [0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0],
                            "hold_seconds": 0,
                        }],
                        "transitions": [{"duration_seconds": 0.1}],
                        "ending": {"behavior": "release"},
                    },
                )
            self.assertEqual(result["commandsExecuted"], 2)
            self.assertTrue(controller.released)
        finally:
            g1_robot._arm_sdk_controller = original_controller

    def test_approved_arm_motion_and_locomotion_start_concurrently_and_join(self):
        arm_started = g1_robot.threading.Event()
        locomotion_started = g1_robot.threading.Event()

        class FakeLocoClient:
            def StopMove(self):
                return 0

        class FakeController:
            def move_to(self, target, stop_requested, duration_seconds):
                arm_started.set()
                if not locomotion_started.wait(1):
                    raise AssertionError("locomotion did not start alongside the arm")
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                return None

            def release(self):
                return None

        def fake_move(*args, **kwargs):
            locomotion_started.set()
            if not arm_started.wait(1):
                raise AssertionError("arm did not start alongside locomotion")
            return None, (0.0, 0.0, 0.0)

        original_controller = g1_robot._arm_sdk_controller
        g1_robot._arm_sdk_controller = FakeController()
        try:
            with patch.object(g1_robot, "_client", FakeLocoClient()), \
                    patch.object(g1_robot, "_require_locomotion_ready"), \
                    patch.object(g1_robot, "robot_low_state", return_value={"status": "available"}), \
                    patch.object(g1_robot, "_validate_arm_test_stationary_state"), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    'with robot.concurrent():\n'
                        '    with robot.sequence():\n'
                        '        robot.arm_motion("arm-motion-id")\n'
                        '        robot.wait(1)\n'
                        '    with robot.sequence():\n'
                        '        robot.walktime(0.1)\n'
                        '        robot.wait(1)',
                    arm_motion_provider=lambda workspace_id: {
                        "id": workspace_id,
                        "keyframes": [{
                            "target_rad": [0.0, 0.0, 0.0, 0.5, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0],
                            "hold_seconds": 0,
                        }],
                        "transitions": [{"duration_seconds": 0.1}],
                        "ending": {"behavior": "release"},
                    },
                )
            self.assertEqual(result["commandsExecuted"], 4)
            self.assertTrue(arm_started.is_set())
            self.assertTrue(locomotion_started.is_set())
        finally:
            g1_robot._arm_sdk_controller = original_controller

    def test_concurrent_gesture_policies_stop_or_finish_cycle_when_peer_ends(self):
        target_one = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target_one[0] += 0.3
        target_two = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target_two[0] += 0.6
        workspace = {
            "id": "gesture-workspace",
            "motion_type": "gesture",
            "keyframes": [
                {"target_rad": target_one, "transition_seconds": 0.1, "hold_seconds": 0.03},
                {"target_rad": target_two, "transition_seconds": 0.1, "hold_seconds": 0.03},
            ],
            "transitions": [
                {"duration_seconds": 0.1},
                {"duration_seconds": 0.1},
            ],
            "return_transition_seconds": 0.2,
            "ending": {"behavior": "release_in_final"},
            "lifecycle": {"test_evidence": {"gesture_cycle_tested": True}},
        }

        class FakeController:
            def __init__(self):
                self.position = tuple(g1_robot.DEFAULT_ARM_POSE_RAD)
                self.moves = []

            def measured_arm_positions(self):
                return self.position

            def move_to(self, target, stop_requested, duration_seconds):
                self.position = tuple(target)
                self.moves.append(self.position)
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                g1_robot.time.sleep(0.05)

            def release(self):
                pass

        original_controller = g1_robot._arm_sdk_controller
        try:
            for method, expected_targets in (
                (
                    "gesture_while_stop",
                    [tuple(target_one), tuple(g1_robot.DEFAULT_ARM_POSE_RAD)],
                ),
                (
                    "gesture_while_finish",
                    [
                        tuple(target_one),
                        tuple(target_two),
                        tuple(g1_robot.DEFAULT_ARM_POSE_RAD),
                    ],
                ),
            ):
                controller = FakeController()
                g1_robot._arm_sdk_controller = controller
                with patch.object(g1_robot, "_client", object()), \
                    patch.object(g1_robot, "_require_legacy_arm_released"), \
                    patch.object(g1_robot, "robot_low_state", return_value={"status": "available"}), \
                    patch.object(g1_robot, "_validate_arm_test_stationary_state"), \
                    patch.object(g1_robot, "_require_locomotion_ready"), \
                    patch.object(
                        g1_robot,
                        "_move",
                        side_effect=lambda *args, **kwargs: (
                            g1_robot.time.sleep(0.01) or None,
                            (0.0, 0.0, 0.0),
                        ),
                    ):
                    g1_robot.execute_robot_program(
                        "with robot.concurrent():\n"
                        f'    robot.{method}("gesture-workspace", 3)\n'
                        "    robot.walktime(0.1)",
                        arm_motion_provider=lambda workspace_id: workspace,
                    )
                self.assertEqual(controller.moves, expected_targets)
        finally:
            g1_robot._arm_sdk_controller = original_controller

    def test_approved_arm_workspace_obeys_timing_and_releases_control_on_success_or_stop(self):
        class FakeController:
            def __init__(self, fail_on_move=False):
                self.fail_on_move = fail_on_move
                self.moves = []
                self.holds = []
                self.released = False

            def move_to(self, target, stop_requested, duration_seconds):
                self.moves.append((target, duration_seconds))
                if self.fail_on_move:
                    raise g1_robot.G1ArmSdkError("Legacy arm motion stopped.")
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                self.holds.append((target, duration))

            def release(self):
                self.released = True

        workspace = {
            "keyframes": [{
                "target_rad": [0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0],
                "transition_seconds": 2.0,
                "hold_seconds": 0.5,
            }],
            "ending": {"behavior": "release_in_final"},
        }
        controller = FakeController()
        result = g1_robot.execute_approved_arm_workspace(workspace, controller)
        self.assertEqual(result["movement_duration_seconds"], 2.0)
        self.assertEqual(len(controller.moves), 1)
        self.assertEqual(
            controller.holds,
            [(tuple([0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]), 0.5)],
        )
        self.assertTrue(controller.released)

        stopped_controller = FakeController(fail_on_move=True)
        with self.assertRaisesRegex(HTTPException, "stopped"):
            g1_robot.execute_approved_arm_workspace(workspace, stopped_controller)
        self.assertTrue(stopped_controller.released)

    def test_pose_workspace_holds_then_returns_to_default_at_requested_speed(self):
        class FakeController:
            def __init__(self):
                self.position = tuple(g1_robot.DEFAULT_ARM_POSE_RAD)
                self.moves = []
                self.holds = []
                self.released = False

            def measured_arm_positions(self):
                return self.position

            def move_to(self, target, stop_requested, duration_seconds, **options):
                target = tuple(target)
                self.moves.append((target, duration_seconds, options))
                self.position = target
                return duration_seconds

            def hold(self, target, duration, stop_requested, **options):
                self.holds.append((tuple(target), duration))

            def release(self):
                self.released = True

        target = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target[0] += 0.6
        workspace = {
            "keyframes": [{
                "target_rad": target,
                "transition_seconds": 0.6 / 3,
                "hold_seconds": 1,
            }],
            "ending": {"behavior": "release_in_final"},
        }
        controller = FakeController()
        result = g1_robot.execute_approved_arm_workspace(
            workspace,
            controller,
            speed_rad_s=3,
            hold_seconds=0.25,
            return_to_default=True,
        )
        self.assertEqual([move[0] for move in controller.moves], [
            tuple(target),
            tuple(g1_robot.DEFAULT_ARM_POSE_RAD),
        ])
        self.assertAlmostEqual(controller.moves[0][1], 0.3)
        self.assertAlmostEqual(controller.moves[1][1], 0.3)
        self.assertEqual(controller.moves[0][2], {})
        self.assertEqual(controller.holds, [(tuple(target), 0.25)])
        self.assertEqual(result["ending_behavior"], "return_to_default")
        self.assertTrue(controller.released)

        fast_workspace = {
            "trajectory_profile": "smoothstep",
            "keyframes": [{
                "target_rad": target,
                "waist_yaw_rad": 0.0,
                "transition_seconds": 0.03,
                "hold_seconds": 0,
            }],
            "ending": {"behavior": "release_in_final"},
        }
        fast_controller = FakeController()
        g1_robot.execute_approved_arm_workspace(
            fast_workspace,
            fast_controller,
            speed_rad_s=None,
        )
        self.assertAlmostEqual(fast_controller.moves[0][1], 0.03)

        recorded_workspace = {**workspace, "trajectory_profile": "recorded_linear"}
        recorded_controller = FakeController()
        g1_robot.execute_approved_arm_workspace(
            recorded_workspace,
            recorded_controller,
            speed_rad_s=3,
            hold_seconds=0.25,
            return_to_default=True,
        )
        self.assertAlmostEqual(recorded_controller.moves[0][1], 0.2)
        self.assertAlmostEqual(recorded_controller.moves[1][1], 0.2)
        self.assertEqual(recorded_controller.moves[0][2], {"profile": "recorded_linear"})

        timestamped_workspace = {
            **workspace,
            "trajectory_profile": "recorded_linear",
            "source_recording": {"id": "legacy-wave", "label": "Legacy recording · Wave"},
            "return_samples": [{
                "target_rad": [target[0] - 0.4, *target[1:]],
                "waist_yaw_rad": 0.2,
                "transition_seconds": 0.07,
            }],
            "return_transition_seconds": 0.1,
            "keyframes": [{
                **workspace["keyframes"][0],
                "waist_yaw_rad": 0.4,
                "transition_seconds": 0.1,
            }],
        }
        timestamped_controller = FakeController()
        g1_robot.execute_approved_arm_workspace(
            timestamped_workspace,
            timestamped_controller,
            speed_rad_s=3,
        )
        self.assertEqual(
            [move[1] for move in timestamped_controller.moves],
            [0.1, 0.07],
        )
        self.assertEqual(
            timestamped_controller.moves[1][2],
            {"profile": "recorded_linear", "waist_yaw_rad": 0.2},
        )

        timestamped_return_controller = FakeController()
        g1_robot.execute_approved_arm_workspace(
            timestamped_workspace,
            timestamped_return_controller,
            speed_rad_s=3,
            return_to_default=True,
        )
        self.assertEqual(
            [move[1] for move in timestamped_return_controller.moves],
            [0.1, 0.07, 0.1],
        )
        self.assertEqual(
            timestamped_return_controller.moves[0][2],
            {"profile": "recorded_linear", "waist_yaw_rad": 0.4},
        )
        self.assertEqual(
            timestamped_return_controller.moves[1][2],
            {"profile": "recorded_linear", "waist_yaw_rad": 0.2},
        )

        naturalized_workspace = {
            **workspace,
            "trajectory_profile": "ruckig",
            "naturalization": {
                "parameters": {
                    "max_velocity_rad_s": 1.25,
                    "max_acceleration_rad_s2": 2.5,
                    "max_jerk_rad_s3": 9.0,
                },
            },
        }
        naturalized_controller = FakeController()
        g1_robot.execute_approved_arm_workspace(
            naturalized_workspace,
            naturalized_controller,
            speed_rad_s=3,
            hold_seconds=0.25,
            return_to_default=True,
        )
        self.assertEqual(
            naturalized_controller.moves[0][2],
            {
                "profile": "ruckig",
                "max_velocity_rad_s": 1.25,
                "max_acceleration_rad_s2": 2.5,
                "max_jerk_rad_s3": 9.0,
            },
        )

    def test_gesture_cycle_count_runs_exact_cycles_then_returns_to_default(self):
        first_target = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        first_target[0] += 0.3
        second_target = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        second_target[0] += 0.6
        workspace = {
            "keyframes": [
                {"target_rad": first_target, "transition_seconds": 0.1, "hold_seconds": 0},
                {"target_rad": second_target, "transition_seconds": 0.1, "hold_seconds": 0},
            ],
            "transitions": [
                {"duration_seconds": 0.1},
                {"duration_seconds": 0.1},
            ],
            "return_transition_seconds": 0.2,
            "ending": {"behavior": "release_in_final"},
        }

        class FakeController:
            def __init__(self):
                self.position = tuple(g1_robot.DEFAULT_ARM_POSE_RAD)
                self.moves = []
                self.released = False

            def measured_arm_positions(self):
                return self.position

            def move_to(self, target, stop_requested, duration_seconds):
                self.position = tuple(target)
                self.moves.append(self.position)
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                pass

            def release(self):
                self.released = True

        controller = FakeController()
        result = g1_robot.execute_approved_arm_workspace(
            workspace,
            controller,
            speed_rad_s=3,
            repeat_count=2,
            return_to_default=True,
        )
        self.assertEqual(
            controller.moves,
            [
                tuple(first_target),
                tuple(second_target),
                tuple(first_target),
                tuple(second_target),
                tuple(g1_robot.DEFAULT_ARM_POSE_RAD),
            ],
        )
        self.assertEqual(result["cycle_count"], 2)
        self.assertTrue(controller.released)

    def test_timed_gesture_returns_to_default_when_its_local_deadline_expires(self):
        class FakeController:
            def __init__(self):
                self.position = tuple(g1_robot.DEFAULT_ARM_POSE_RAD)
                self.moves = []
                self.released = False

            def measured_arm_positions(self):
                return self.position

            def move_to(self, target, stop_requested, duration_seconds):
                target = tuple(target)
                self.moves.append(target)
                self.position = target
                if target != tuple(g1_robot.DEFAULT_ARM_POSE_RAD) and stop_requested():
                    raise g1_robot.G1ArmSdkError("Timed gesture ended.")
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                pass

            def release(self):
                self.released = True

        target = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target[0] += 0.6
        workspace = {
            "keyframes": [{
                "target_rad": target,
                "transition_seconds": 0.2,
                "hold_seconds": 0,
            }],
            "return_transition_seconds": 0.2,
            "ending": {"behavior": "release_in_final"},
        }
        controller = FakeController()
        with patch.object(g1_robot.time, "monotonic", side_effect=[0, 0.1, 0.6, 0.7]):
            result = g1_robot.execute_approved_arm_workspace(
                workspace,
                controller,
                speed_rad_s=3,
                run_for_seconds=0.5,
                return_to_default=True,
            )
        self.assertEqual(controller.moves, [
            tuple(target),
            tuple(g1_robot.DEFAULT_ARM_POSE_RAD),
        ])
        self.assertTrue(result["timed_completion"])
        self.assertTrue(controller.released)

    def test_gesture_repeat_modes_finish_a_cycle_or_stop_then_return_to_default(self):
        target_one = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target_one[0] += 0.3
        target_two = list(g1_robot.DEFAULT_ARM_POSE_RAD)
        target_two[0] += 0.6
        workspace = {
            "keyframes": [
                {"target_rad": target_one, "transition_seconds": 0.1, "hold_seconds": 0},
                {"target_rad": target_two, "transition_seconds": 0.1, "hold_seconds": 0},
            ],
            "transitions": [
                {"duration_seconds": 0.1},
                {"duration_seconds": 0.1},
            ],
            "return_transition_seconds": 0.2,
            "ending": {"behavior": "release_in_final"},
        }

        class FakeController:
            def __init__(self, on_move=None):
                self.position = tuple(g1_robot.DEFAULT_ARM_POSE_RAD)
                self.moves = []
                self.on_move = on_move
                self.released = False

            def measured_arm_positions(self):
                return self.position

            def move_to(self, target, stop_requested, duration_seconds):
                self.position = tuple(target)
                self.moves.append(self.position)
                if self.on_move:
                    self.on_move(self.position)
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                pass

            def release(self):
                self.released = True

        controller = FakeController()
        with patch.object(g1_robot.time, "monotonic", side_effect=[0, 0.2, 0.3]):
            result = g1_robot.execute_approved_arm_workspace(
                workspace,
                controller,
                speed_rad_s=3,
                finish_after_seconds=0.1,
                repeat_until_finished=True,
                return_to_default=True,
            )
        self.assertEqual(controller.moves, [
            tuple(target_one),
            tuple(target_two),
            tuple(g1_robot.DEFAULT_ARM_POSE_RAD),
        ])
        self.assertTrue(result["timed_completion"])

        stop_event = g1_robot.threading.Event()
        stopped_controller = FakeController(
            on_move=lambda target: stop_event.set() if target == tuple(target_one) else None,
        )
        result = g1_robot.execute_approved_arm_workspace(
            workspace,
            stopped_controller,
            speed_rad_s=3,
            stop_when=stop_event,
            repeat_until_finished=True,
            return_to_default=True,
        )
        self.assertEqual(stopped_controller.moves, [
            tuple(target_one),
            tuple(g1_robot.DEFAULT_ARM_POSE_RAD),
        ])
        self.assertTrue(result["timed_completion"])

    def test_approved_schema_two_workspace_executes_standalone_transition_durations(self):
        class FakeController:
            def __init__(self):
                self.moves = []

            def move_to(self, target, stop_requested, duration_seconds):
                self.moves.append(duration_seconds)
                return duration_seconds

            def hold(self, target, duration, stop_requested):
                pass

            def release(self):
                pass

        workspace = {
            "keyframes": [
                {
                    "id": "pose-1",
                    "target_rad": [0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0],
                    "hold_seconds": 0.0,
                },
                {
                    "id": "pose-2",
                    "target_rad": [0.1, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0],
                    "hold_seconds": 0.0,
                },
            ],
            "transitions": [
                {
                    "id": "transition-1", "from_keyframe_id": None,
                    "to_keyframe_id": "pose-1", "duration_seconds": 0.0,
                },
                {
                    "id": "transition-2", "from_keyframe_id": "pose-1",
                    "to_keyframe_id": "pose-2", "duration_seconds": 0.75,
                },
            ],
            "ending": {"behavior": "release_in_final"},
        }
        controller = FakeController()
        result = g1_robot.execute_approved_arm_workspace(workspace, controller)
        self.assertEqual(controller.moves, [g1_robot.CONTROL_PERIOD_SECONDS, 0.75])
        self.assertEqual(result["movement_duration_seconds"], 0.754)

    def test_navigation_sdk_velocity_uses_a_short_bounded_lease_and_stopmove(self):
        class FakeLoco:
            def __init__(self):
                self.commands = []

            def GetFsmId(self):
                return 0, 500

            def SetVelocity(self, *args):
                self.commands.append(("SetVelocity", args))
                return 0

            def StopMove(self):
                self.commands.append(("StopMove",))
                return 0

        fake = FakeLoco()
        with patch.object(g1_robot, "_client", fake), patch.object(g1_robot, "_run_lock") as run_lock, \
                patch.object(g1_robot, "_navigation_velocity", (0.0, 0.0, 0.0)), \
                patch.object(g1_robot, "_navigation_velocity_updated_at", None), \
                patch.object(g1_robot.time, "monotonic", return_value=1.0):
            run_lock.locked.return_value = False
            result = g1_robot.navigation_set_velocity(0.15, -0.2)
            stopped = g1_robot.stop_navigation_velocity()
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(fake.commands[0], ("SetVelocity", (0.03, 0.0, -0.06, 0.25)))
        self.assertEqual(fake.commands[1], ("StopMove",))
        self.assertTrue(stopped["stop_request_accepted"])
        self.assertFalse(stopped["physical_stop_verified"])

        with patch.object(g1_robot, "_client", fake), patch.object(g1_robot, "_run_lock") as run_lock:
            run_lock.locked.return_value = False
            with self.assertRaisesRegex(HTTPException, "bounded SDK limits"):
                g1_robot.navigation_set_velocity(0.21, 0.0)

    def test_navigation_velocity_reversal_slews_through_zero_before_reversing(self):
        class FakeLoco:
            def __init__(self):
                self.commands = []

            def GetFsmId(self):
                return 0, 500

            def SetVelocity(self, *args):
                self.commands.append(args)
                return 0

        fake = FakeLoco()
        clock = {"now": 1.0}
        with patch.object(g1_robot, "_client", fake), patch.object(g1_robot, "_run_lock") as run_lock, \
                patch.object(g1_robot, "_navigation_velocity", (0.0, 0.0, 0.0)), \
                patch.object(g1_robot, "_navigation_velocity_updated_at", None), \
                patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock["now"]):
            run_lock.locked.return_value = False
            g1_robot.navigation_set_velocity(0.15, 0.0)
            clock["now"] += 0.1
            g1_robot.navigation_set_velocity(-0.15, 0.0)
            clock["now"] += 0.1
            g1_robot.navigation_set_velocity(-0.15, 0.0)

        self.assertEqual([command[0] for command in fake.commands], [0.03, 0.0, -0.03])

    def test_connection_log_creates_private_session_file(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
            os.environ,
            {"G1_DATA_DIR": temp_dir},
        ), patch.object(g1_robot, "_connection_log_path", None):
            g1_robot._start_connection_log("eth0", 0)
            log_path = g1_robot._connection_log_path
            g1_robot._log_event("connected", interface="eth0", domain=0)

            self.assertTrue(log_path.is_file())
            self.assertEqual(log_path.parent, Path(temp_dir))
            self.assertEqual(
                [json.loads(line)["event"] for line in log_path.read_text().splitlines()],
            ["connection_attempt", "connected"],
            )
            self.assertEqual(log_path.stat().st_mode & 0o777, 0o600)

    def test_loop_compiles_to_bounded_physical_commands(self):
        commands = parse_robot_program(
            'robot.stand()\n'
            'for count in range(0, 2):\n'
            '    robot.walk(2)\n'
            '    robot.turn("left")\n'
        )

        self.assertEqual(
            [command["method"] for command in commands],
            ["stand", "walk", "turn", "walk", "turn"],
        )
        self.assertEqual(commands[-1]["degrees"], 90)

    def test_named_180_turn_uses_the_same_validated_in_place_sdk_mapping(self):
        parsed = parse_robot_program("robot.turn_around_180()")
        self.assertEqual(parsed, [{
            "method": "turn_around_180",
            "direction": "left",
            "degrees": 180,
        }])
        with self.assertRaisesRegex(CommandValidationError, "takes no arguments"):
            parse_robot_program("robot.turn_around_180(90)")

        class FakeLocoClient:
            def GetFsmId(self):
                return (0, 500)

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(
                g1_robot,
                "_move",
                return_value=(None, (0.0, 0.0, 0.0)),
            ) as move:
                result = g1_robot.execute_robot_program("robot.turn_around_180()")
            self.assertEqual(move.call_count, 1)
            self.assertEqual(move.call_args.args[:3], (0, 0, 0.6))
            self.assertAlmostEqual(
                move.call_args.args[3],
                math.pi / g1_robot._TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND_BY_COMMAND[
                    ("left", 180)
                ],
            )
            self.assertEqual(result["status"], "completed")

            with patch.object(
                g1_robot,
                "_move",
                return_value=(None, (0.0, 0.0, 0.0)),
            ) as move:
                g1_robot.execute_robot_program('robot.turn("right", 90)')
            self.assertEqual(
                move.call_args.args[:3],
                (*g1_robot._RIGHT_90_TURN_PIVOT_CORRECTION_VELOCITY, -0.6),
            )
            self.assertAlmostEqual(
                move.call_args.args[3],
                math.radians(90)
                / g1_robot._TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND_BY_COMMAND[
                    ("right", 90)
                ],
            )
        finally:
            g1_robot._client = original_client

    def test_distance_condition_preserves_both_validated_branches(self):
        nodes = parse_robot_program(
            "if robot.front_distance_m() < 1.25:\n"
            "    robot.walk(2)\n"
            "else:\n"
            '    robot.turn("left", 90)'
        )
        self.assertEqual(
            nodes,
            [{
                "type": "condition",
                "sensor": "front_distance_m",
                "operator": "<",
                "threshold": 1.25,
                "then": [{"method": "walk", "steps": 2}],
                "else": [{"method": "turn", "direction": "left", "degrees": 90}],
            }],
        )

    def test_boolean_condition_parses_as_a_structured_branch(self):
        nodes = parse_robot_program(
            "obstacle_detected = True\n"
            "if obstacle_detected:\n"
            "    robot.stand()\n"
            "else:\n"
            "    robot.stand_to_squat()"
        )
        self.assertEqual(nodes[0], {
            "type": "boolean_assignment",
            "name": "obstacle_detected",
            "value": True,
        })
        self.assertEqual(nodes[1]["variable"], "obstacle_detected")
        self.assertEqual(nodes[1]["then"][0]["method"], "stand")
        self.assertEqual(nodes[1]["else"][0]["method"], "stand_to_squat")

    def test_boolean_condition_executes_only_the_selected_supported_branch(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_ids = []

            def SetFsmId(self, fsm_id):
                self.fsm_ids.append(fsm_id)
                return 0

        program = (
            "obstacle_detected = True\n"
            "if obstacle_detected:\n"
            "    robot.stand()\n"
            "else:\n"
            "    robot.stand_to_squat()"
        )
        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            result = g1_robot.execute_robot_program(program)
            self.assertEqual(client.fsm_ids, [500])
            self.assertEqual(result["conditionsEvaluated"][0]["branch"], "then")

            client.fsm_ids.clear()
            result = g1_robot.execute_robot_program(program.replace("= True", "= False"))
            self.assertEqual(client.fsm_ids, [706])
            self.assertEqual(result["conditionsEvaluated"][0]["branch"], "else")
        finally:
            g1_robot._client = original_client

    def test_boolean_condition_rejects_unassigned_names_and_dynamic_expressions(self):
        for code in (
            "if obstacle_detected:\n    robot.stand()",
            "obstacle_detected = robot.getfsm()\nrobot.stand()",
            "obstacle_detected = True\nif robot.getfsm():\n    robot.stand()",
            "obstacle_detected = True\nif not obstacle_detected:\n    robot.stand()",
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_distance_condition_loops_remain_structured_and_are_bounded(self):
        nodes = parse_robot_program(
            "for _ in range(2):\n"
            "    if robot.front_distance_m() <= 0.5:\n"
            "        robot.walktime(0.2)\n"
            "    else:\n"
            '        robot.turn("right", 45)'
        )
        self.assertEqual(nodes[0]["type"], "repeat")
        self.assertEqual(nodes[0]["times"], 2)
        self.assertEqual(nodes[0]["body"][0]["type"], "condition")

    def test_rear_distance_condition_is_parsed_and_uses_rear_sensor(self):
        nodes = parse_robot_program(
            "if robot.rear_distance_m() < 0.8:\n"
            "    robot.backward(1)\n"
            "else:\n"
            '    robot.turn("left", 90)'
        )
        self.assertEqual(nodes[0]["sensor"], "rear_distance_m")
        self.assertEqual(nodes[0]["then"][0]["method"], "backward")

        class FakeLocoClient:
            def __init__(self):
                self.fsm_ids = []

            def SetFsmId(self, fsm_id):
                self.fsm_ids.append(fsm_id)
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(
                g1_robot,
                "get_rear_distance_sample",
                return_value={"distance_m": 0.5, "age_ms": 25, "timestamp": "sample"},
            ) as rear_sample, patch.object(g1_robot, "get_front_distance_sample") as front_sample:
                result = g1_robot.execute_robot_program(
                    "if robot.rear_distance_m() < 0.8:\n"
                    "    robot.stand()\n"
                    "else:\n"
                    "    robot.stand_to_squat()"
                )
            rear_sample.assert_called_once_with()
            front_sample.assert_not_called()
            self.assertEqual(client.fsm_ids, [500])
            self.assertEqual(result["conditionsEvaluated"][0]["sensor"], "rear_distance_m")
        finally:
            g1_robot._client = original_client

    def test_distance_condition_rejects_unsupported_or_unbounded_predicates(self):
        for code in (
            "if robot.distance() < 1:\n    robot.stand()",
            "if robot.side_distance_m() < 1:\n    robot.stand()",
            "if robot.front_distance_m() < robot.getfsm():\n    robot.stand()",
            "if robot.front_distance_m() ** 2 < 1:\n    robot.stand()",
            "if robot.front_distance_m() < 40.1:\n    robot.stand()",
            "if robot.front_distance_m() < 1:\n    robot.stand()\nelif robot.front_distance_m() < 2:\n    robot.walk(1)",
            "if robot.front_distance_m() < 1:\n    pass",
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_backend_executes_only_branch_selected_by_live_distance(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_ids = []

            def SetFsmId(self, fsm_id):
                self.fsm_ids.append(fsm_id)
                return 0

        program = (
            "if robot.front_distance_m() < 1:\n"
            "    robot.stand()\n"
            "else:\n"
            "    robot.stand_to_squat()"
        )
        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            with patch.object(
                g1_robot,
                "get_front_distance_sample",
                return_value={"distance_m": 0.75, "age_ms": 20, "timestamp": "sample"},
            ):
                result = g1_robot.execute_robot_program(program)
            self.assertEqual(client.fsm_ids, [500])
            self.assertEqual(result["conditionsEvaluated"][0]["branch"], "then")
            self.assertEqual(result["commandsExecuted"], 1)

            client.fsm_ids.clear()
            with patch.object(
                g1_robot,
                "get_front_distance_sample",
                return_value={"distance_m": 1.2, "age_ms": 50, "timestamp": "sample"},
            ):
                result = g1_robot.execute_robot_program(program)
            self.assertEqual(client.fsm_ids, [706])
            self.assertEqual(result["conditionsEvaluated"][0]["branch"], "else")
        finally:
            g1_robot._client = original_client

    def test_clear_sector_selects_no_near_obstacle_branch(self):
        class FakeLocoClient:
            def SetFsmId(self, fsm_id):
                return 0

        original_client = g1_robot._client
        g1_robot._client = FakeLocoClient()
        try:
            with patch.object(
                g1_robot,
                "get_front_distance_sample",
                return_value={
                    "distance_m": None,
                    "clear": True,
                    "max_range_m": 40.0,
                    "age_ms": 15,
                    "timestamp": "sample",
                },
            ):
                result = g1_robot.execute_robot_program(
                    "if robot.front_distance_m() < 1:\n"
                    "    robot.stand()\n"
                    "else:\n"
                    "    robot.stand_to_squat()"
                )
        finally:
            g1_robot._client = original_client

        self.assertEqual(result["conditionsEvaluated"][0]["branch"], "else")
        self.assertTrue(result["conditionsEvaluated"][0]["clear"])

    def test_clear_sector_aborts_ambiguous_distance_threshold_and_requests_stop(self):
        class FakeLocoClient:
            def __init__(self):
                self.stop_count = 0

            def SetFsmId(self, fsm_id):
                return 0

            def StopMove(self):
                self.stop_count += 1
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(
                g1_robot,
                "get_front_distance_sample",
                return_value={
                    "distance_m": None,
                    "clear": True,
                    "max_range_m": 39.5,
                    "age_ms": 15,
                    "timestamp": "sample",
                },
            ), self.assertRaisesRegex(HTTPException, "comparison < 40 m is ambiguous"):
                g1_robot.execute_robot_program(
                    "if robot.front_distance_m() < 40:\n"
                    "    robot.stand()\n"
                    "else:\n"
                    "    robot.stand_to_squat()"
                )
        finally:
            g1_robot._client = original_client

        self.assertEqual(client.stop_count, 1)

    def test_invalid_distance_requests_sdk_stop_and_aborts_without_else(self):
        class FakeLocoClient:
            def __init__(self):
                self.stop_count = 0

            def SetFsmId(self, fsm_id):
                return 0

            def StopMove(self):
                self.stop_count += 1
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(
                g1_robot,
                "get_front_distance_sample",
                side_effect=g1_robot.DistanceSensorError("MID-360 sample is stale"),
            ):
                with self.assertRaises(HTTPException) as raised:
                    g1_robot.execute_robot_program(
                        "if robot.front_distance_m() < 1:\n"
                        "    robot.stand()\n"
                        "else:\n"
                        "    robot.stand_to_squat()"
                    )
            self.assertEqual(raised.exception.status_code, 503)
            self.assertIn("stop was requested", raised.exception.detail)
            self.assertEqual(client.stop_count, 1)
        finally:
            g1_robot._client = original_client

    def test_unavailable_rear_sample_requests_stop_and_aborts(self):
        class FakeLocoClient:
            def __init__(self):
                self.stop_count = 0

            def StopMove(self):
                self.stop_count += 1
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(
                g1_robot,
                "get_rear_distance_sample",
                side_effect=g1_robot.DistanceSensorError("rear-sector sample unavailable"),
            ):
                with self.assertRaises(HTTPException) as raised:
                    g1_robot.execute_robot_program(
                        "if robot.rear_distance_m() < 1:\n"
                        "    robot.stand()\n"
                        "else:\n"
                        "    robot.backward(1)"
                    )
            self.assertEqual(raised.exception.status_code, 503)
            self.assertIn("stop was requested", raised.exception.detail)
            self.assertEqual(client.stop_count, 1)
        finally:
            g1_robot._client = original_client

    def test_safe_mode_stops_forward_motion_before_sending_velocity_and_continues_program(self):
        class FakeLocoClient:
            def __init__(self):
                self.velocities = []
                self.fsm_ids = []

            def SetVelocity(self, *values):
                self.velocities.append(values)
                return 0

            def SetFsmId(self, fsm_id):
                self.fsm_ids.append(fsm_id)
                return 0

        client = FakeLocoClient()
        obstacle = {"distance_m": 0.6, "clear": False, "max_range_m": 40.0}
        with patch.object(g1_robot, "_client", client), patch.object(
            g1_robot, "_require_locomotion_ready"
        ), patch.object(g1_robot, "get_front_distance_sample", return_value=obstacle):
            result = g1_robot.execute_robot_program(
                "robot.walktime(1)\nrobot.stand()",
                safe_mode=True,
            )

        self.assertEqual(client.velocities, [(0.0, 0.0, 0.0, 1.0)])
        self.assertEqual(client.fsm_ids, [500])
        self.assertEqual(result["safetyInterventions"][0]["status"], "stopped")

    def test_safe_mode_skips_legacy_arm_on_unavailable_sensor_and_continues(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_ids = []

            def SetFsmId(self, fsm_id):
                self.fsm_ids.append(fsm_id)
                return 0

        class FakeArmClient:
            def __init__(self):
                self.actions = []

            def ExecuteAction(self, action_id):
                self.actions.append(action_id)
                return 0

        loco = FakeLocoClient()
        arm = FakeArmClient()
        with patch.object(g1_robot, "_client", loco), patch.object(
            g1_robot, "_arm_client", arm
        ), patch.object(
            g1_robot,
            "get_front_distance_sample",
            side_effect=g1_robot.DistanceSensorError("sample is stale"),
        ):
            result = g1_robot.execute_robot_program(
                'robot.arm_action("clap")\nrobot.stand()',
                safe_mode=True,
            )

        self.assertEqual(arm.actions, [])
        self.assertEqual(loco.fsm_ids, [500])
        self.assertEqual(result["safetyInterventions"][0]["status"], "skipped")
        self.assertIn("stale", result["safetyInterventions"][0]["reason"])

    def test_safe_mode_allows_sideways_motion_when_registered_swept_path_is_clear(self):
        class FakeLocoClient:
            def __init__(self):
                self.velocities = []

            def GetFsmId(self):
                return 0, 500

            def SetVelocity(self, *values):
                self.velocities.append(values)
                return 0

        client = FakeLocoClient()
        clear_snapshot = {
            "ready": True,
            "localization": {
                "ready": True,
                "frame_id": "map",
                "pose": {"x": 0.0, "y": 0.0, "z": 0.0, "yaw_rad": 0.0},
            },
            "registeredObstacles": {
                "ready": True,
                "frame_id": "map",
                "age_ms": 50,
                "points": [],
            },
            "liveObstacles": {
                "ready": True,
                "frame_id": "map",
                "age_ms": 50,
                "points": [],
            },
        }
        with patch.object(g1_robot, "_client", client), patch.object(
            g1_robot, "current_navigation_safety_snapshot", return_value=clear_snapshot
        ):
            result = g1_robot.execute_robot_program('robot.sidestep("left")', safe_mode=True)

        movement_velocities = [values[1] for values in client.velocities[:-1]]
        self.assertLess(movement_velocities[0], 0.001)
        self.assertGreater(max(movement_velocities), 0.0)
        self.assertLessEqual(max(movement_velocities), 0.2)
        self.assertEqual(client.velocities[-1][:3], (0.0, 0.0, 0.0))
        self.assertEqual(result.get("safetyInterventions", []), [])

    def test_motion_values_are_bounded(self):
        commands = parse_robot_program('robot.walktime(99)')
        self.assertEqual(commands[0]["seconds"], 10)
        self.assertEqual(parse_robot_program("robot.walk(99)")[0]["steps"], 20)
        self.assertEqual(parse_robot_program('robot.sidestep("left", 99)')[0]["steps"], 20)
        with self.assertRaisesRegex(CommandValidationError, "integer"):
            parse_robot_program("robot.walk(1.5)")

    def test_wait_is_bounded_without_aggregate_program_duration_limit(self):
        self.assertEqual(
            parse_robot_program("robot.wait(2)"),
            [{"method": "wait", "seconds": 2}],
        )
        self.assertEqual(
            parse_robot_program("robot.wait(99)"),
            [{"method": "wait", "seconds": 20}],
        )
        self.assertEqual(
            parse_robot_program("robot.wait(20)"),
            [{"method": "wait", "seconds": 20}],
        )
        self.assertEqual(
            len(parse_robot_program("robot.wait(20)\nrobot.wait(20)\nrobot.wait(20)\nrobot.wait(1)")),
            4,
        )
        with self.assertRaisesRegex(CommandValidationError, "whole number"):
            parse_robot_program("robot.wait()")
        for code in ("robot.wait(0.1)", "robot.wait(1.5)"):
            with self.subTest(code=code), self.assertRaisesRegex(CommandValidationError, "integer"):
                parse_robot_program(code)

    def test_sit_command_is_rejected(self):
        with self.assertRaisesRegex(CommandValidationError, "Unknown robot command: sit"):
            parse_robot_program("robot.sit()")
        with self.assertRaisesRegex(CommandValidationError, "Unknown robot command: sit"):
            parse_robot_program("robot.sit(1)")

    def test_arm_presets_accept_only_known_names_and_resolve_official_ids(self):
        expected = {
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

        for action, action_id in expected.items():
            with self.subTest(action=action):
                self.assertEqual(
                    parse_robot_program(f'robot.arm_action("{action}")'),
                    [{"method": "arm_action", "action": action, "action_id": action_id}],
                )

    def test_arm_presets_only_release_when_the_program_explicitly_requests_it(self):
        parsed = parse_robot_program(
                'for _ in range(2):\n'
                '    robot.arm_action("hands up")\n'
                '    for _ in range(2):\n'
                '        robot.wait(10)\n'
                '    robot.arm_action("release arm")\n'
                '    robot.arm_action("face wave")'
            )
        arm_actions = [command for command in parsed if command["method"] == "arm_action"]
        self.assertEqual(
            arm_actions,
            [
                {"method": "arm_action", "action": "hands up", "action_id": 15},
                {"method": "arm_action", "action": "release arm", "action_id": 99},
                {"method": "arm_action", "action": "face wave", "action_id": 25},
                {"method": "arm_action", "action": "hands up", "action_id": 15},
                {"method": "arm_action", "action": "release arm", "action_id": 99},
                {"method": "arm_action", "action": "face wave", "action_id": 25},
            ],
        )

        for code in (
            'robot.arm_action("heart")',
            'robot.arm_action("right heart")',
            'robot.arm_action(15)',
            'robot.arm_action("taught action")',
            'robot.arm_action("hands up", 15)',
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_held_arm_presets_can_be_followed_by_another_arm_block(self):
        with self.assertRaisesRegex(CommandValidationError, "gesture is still active"):
            parse_robot_program(
                'robot.arm_action("hands up")\n'
                'robot.walk(2)\n'
                'robot.arm_action("reject")'
            )
        released_early = parse_robot_program(
            'robot.arm_action("hands up")\n'
            'robot.say("Hello", 1)\n'
            'robot.arm_action("release arm")\n'
            'robot.arm_action("reject")'
        )
        self.assertEqual(
            [command["action"] for command in released_early if command["method"] == "arm_action"],
            ["hands up", "release arm", "reject"],
        )
        self.assertEqual(
            [command["action"] for command in parse_robot_program(
                'robot.arm_action("hands up")\n'
                'for _ in range(2):\n'
                '    robot.wait(10)\n'
                'robot.arm_action("reject")'
            ) if command["method"] == "arm_action"],
            ["hands up", "reject"],
        )
        self.assertEqual(
            [command["action"] for command in parse_robot_program(
                'robot.arm_action("clap")\n'
                'robot.arm_action("hands up")'
            )],
            ["clap", "hands up"],
        )

    def test_timed_arm_holds_still_require_release_before_another_arm_block(self):
        with self.assertRaisesRegex(CommandValidationError, "intentionally held"):
            parse_robot_program(
                'robot.hold_arm("hands up", 3)\n'
                'robot.arm_action("reject")'
            )

    def test_arm_release_flow_checks_all_conditional_paths(self):
        self.assertEqual(
            parse_robot_program(
                'robot.arm_action("hands up")\n'
                'if robot.front_distance_m() < 1:\n'
                '    for _ in range(2):\n'
                '        robot.wait(10)\n'
                '    robot.arm_action("release arm")\n'
                'else:\n'
                '    for _ in range(2):\n'
                '        robot.wait(10)\n'
                'robot.arm_action("reject")'
            )[-1]["action"],
            "reject",
        )
        self.assertEqual(
            parse_robot_program(
                'robot.arm_action("hands up")\n'
                'if robot.front_distance_m() < 1:\n'
                '    robot.arm_action("release arm")\n'
                'else:\n'
                '    robot.arm_action("release arm")\n'
                'robot.arm_action("reject")'
            )[-1]["action"],
            "reject",
        )

    def test_timed_arm_pose_uses_only_static_presets_and_is_bounded(self):
        self.assertEqual(
            parse_robot_program('robot.hold_arm("hands up", 3)'),
            [{
                "method": "hold_arm",
                "action": "hands up",
                "action_id": 15,
                "seconds": 3.0,
            }],
        )
        self.assertEqual(
            parse_robot_program('robot.hold_arm("hands up", 99)')[0]["seconds"],
            10,
        )
        for code in (
            'robot.hold_arm("release arm", 3)',
            'robot.hold_arm("clap", 3)',
            'robot.hold_arm("hands up")',
            'robot.hold_arm("hands up", 3, 4)',
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_timed_arm_pose_executes_preset_then_waits_without_releasing(self):
        class FakeLocoClient:
            pass

        class FakeArmClient:
            def __init__(self):
                self.actions = []

            def ExecuteAction(self, action_id):
                self.actions.append(action_id)
                return 0

        original_clients = g1_robot._client, g1_robot._arm_client
        arm_client = FakeArmClient()
        g1_robot._client, g1_robot._arm_client = FakeLocoClient(), arm_client
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=False) as wait:
                result = g1_robot.execute_robot_program('robot.hold_arm("hands up", 3)')
            wait.assert_called_once_with(3.0)
            self.assertEqual(arm_client.actions, [15])
            self.assertEqual(result["commandsExecuted"], 1)
        finally:
            g1_robot._client, g1_robot._arm_client = original_clients

    def test_sdk_diagnostics_and_audio_arguments_are_bounded(self):
        commands = parse_robot_program(
            'robot.getfsm()\n'
            'robot.getactions()\n'
            'robot.getvolume()\n'
            'robot.say("Hello, G1", 1)\n'
            'robot.setvolume(120)\n'
            'robot.led(-1, 20, 300)\n'
            'robot.playstop("classroom audio")'
        )

        self.assertEqual(
            commands,
            [
                {"method": "getfsm"},
                {"method": "getactions"},
                {"method": "getvolume"},
                {"method": "say", "text": "Hello, G1", "speaker": 1},
                {"method": "setvolume", "volume": 100},
                {"method": "led", "red": 0, "green": 20, "blue": 255},
                {"method": "playstop", "app_name": "classroom audio"},
            ],
        )

    def test_sdk_audio_rejects_nonliteral_text_and_invalid_app_names(self):
        for code in (
            'robot.say("line\\nbreak", 1)',
            'robot.say("x" * 4, 1)',
            'robot.say("hello", 2)',
            'robot.playstop("../audio")',
            'robot.setvolume(True)',
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_tts_program_can_exceed_thirty_seconds(self):
        long_phrase = "h" * 100
        commands = parse_robot_program(
            (f'robot.say("{long_phrase}", 1)\n' * 3)
            + 'robot.walktime(10)'
        )
        self.assertEqual(len(commands), 4)

    def test_arbitrary_python_and_sim_only_actions_are_rejected(self):
        for code in (
            'import os',
            'robot.moveTo(1, 2)',
            'robot.kickleft("high")',
            'robot.waveleftDegrees(90)',
            'robot.simulate_arm_action("hands up")',
        ):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

    def test_loop_and_expanded_command_limits_remain_without_runtime_cap(self):
        self.assertEqual(
            len(parse_robot_program('for count in range(20):\n    robot.stand()')),
            20,
        )
        with self.assertRaisesRegex(CommandValidationError, "Loop count"):
            parse_robot_program('for count in range(21):\n    robot.stand()')
        self.assertEqual(
            len(parse_robot_program('robot.walktime(10)\n' * 4)),
            4,
        )
        self.assertEqual(
            len(parse_robot_program('robot.arm_action("clap")\n' * 16)),
            16,
        )
        self.assertEqual(
            len(parse_robot_program('robot.stand()\n' * 400)),
            400,
        )
        with self.assertRaisesRegex(CommandValidationError, "expanded commands"):
            parse_robot_program('robot.stand()\n' * 401)

    def test_motion_ramps_up_and_down_before_the_existing_stop_command(self):
        class FakeLocoClient:
            def __init__(self):
                self.calls = []

            def SetVelocity(self, vx, vy, vyaw, duration):
                self.calls.append(("SetVelocity", vx, vy, vyaw, duration))
                return 0

        client = FakeLocoClient()
        clock = {"now": 0.0}

        def advance_clock(seconds):
            clock["now"] += seconds

        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock["now"]), patch.object(
                g1_robot.time, "sleep", side_effect=advance_clock
            ):
                g1_robot._move(0.4, 0, 0, 0.25)
        finally:
            g1_robot._client = original_client

        movement_calls = client.calls[:-1]
        forward_velocities = [call[1] for call in movement_calls]
        self.assertEqual(client.calls[-1], ("SetVelocity", 0.0, 0.0, 0.0, 1.0))
        self.assertEqual(movement_calls[0][1:4], (0.0, 0.0, 0.0))
        self.assertGreater(max(forward_velocities), 0.0)
        self.assertLess(max(forward_velocities), 0.4)
        peak_index = forward_velocities.index(max(forward_velocities))
        self.assertEqual(forward_velocities, sorted(forward_velocities[:peak_index + 1], reverse=False)
                         + sorted(forward_velocities[peak_index + 1:], reverse=True))
        self.assertTrue(all(call[4] == g1_robot._CONTINUOUS_MOVE_DURATION for call in movement_calls))

    def test_consecutive_compatible_commands_keep_velocity_without_boundary_stop(self):
        class FakeLocoClient:
            def __init__(self):
                self.calls = []

            def GetFsmId(self):
                return 0, 500

            def SetVelocity(self, vx, vy, vyaw, duration):
                self.calls.append((clock["now"], vx, vy, vyaw, duration))
                return 0

        clock = {"now": 0.0}
        client = FakeLocoClient()

        def advance_clock(seconds):
            clock["now"] += seconds

        original_client = g1_robot._client
        g1_robot._client = client
        try:
            with patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock["now"]), patch.object(
                g1_robot.time, "sleep", side_effect=advance_clock
            ):
                result = g1_robot.execute_robot_program(
                    "for _ in range(3):\n"
                    "    robot.walktime(0.5)\n"
                    "robot.backwardtime(0.5)"
                )
        finally:
            g1_robot._client = original_client

        self.assertEqual(result["commandsExecuted"], 4)
        for boundary in (0.5, 1.0):
            first_call_after_boundary = next(call for call in client.calls if call[0] >= boundary)
            self.assertGreater(first_call_after_boundary[1], 0.0)
        moving_calls = client.calls[:-1]
        last_positive_index = max(index for index, call in enumerate(moving_calls) if call[1] > 0)
        first_zero_after_start = next(
            index for index, call in enumerate(moving_calls[1:], start=1) if call[1:4] == (0.0, 0.0, 0.0)
        )
        self.assertGreater(first_zero_after_start, last_positive_index)
        first_reverse = next(
            index for index, call in enumerate(moving_calls) if call[1] < 0
        )
        self.assertGreater(first_reverse, first_zero_after_start)
        self.assertEqual(client.calls[-1][1:4], (0.0, 0.0, 0.0))

    def test_robot_program_dispatches_stand_and_locomotion_commands(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_requests = []
                self.fsm_id = 706

            def GetFsmId(self):
                return 0, self.fsm_id

            def SetFsmId(self, fsm_id):
                self.fsm_requests.append(fsm_id)
                self.fsm_id = fsm_id
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        moves = []
        def fake_move(*args, **kwargs):
            moves.append(args)
            return None, (0.0, 0.0, 0.0)
        try:
            with patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    'robot.stand()\nrobot.walk(2)\nrobot.turn("right", 90)'
                )
        finally:
            g1_robot._client = original_client

        self.assertEqual(
            result,
            {"status": "completed", "commandsExecuted": 3, "results": [], "physicalMotionVerified": False},
        )
        self.assertEqual(client.fsm_requests, [500])
        self.assertEqual(
            moves[0][:3],
            (0.4, 0.0, g1_robot._FORWARD_YAW_COMPENSATION_RADIANS_PER_SECOND),
        )
        self.assertAlmostEqual(moves[0][3], 2 * g1_robot._STEP_METERS / 0.30)
        self.assertAlmostEqual(moves[1][2], -0.6)

    def test_step_count_durations_use_calibrated_motion_rates(self):
        speed_durations = [
            ("robot.walk(1)", 0.4, g1_robot._STEP_METERS / 0.30),
            ("robot.backward(1)", -0.4, g1_robot._STEP_METERS / 0.29),
            ("robot.slowwalk(1)", 0.2, g1_robot._STEP_METERS / 0.12),
            (
                "robot.fastwalk(1)",
                0.8,
                (g1_robot._STEP_METERS + 0.256) / 0.503,
            ),
        ]
        for code, speed, duration in speed_durations:
            with self.subTest(code=code):
                command = parse_robot_program(code)[0]
                self.assertAlmostEqual(g1_robot._STEP_METERS, 0.345)
                self.assertAlmostEqual(g1_robot._estimated_duration(command), duration)

    def test_standalone_one_step_commands_compensate_for_startup_distance_loss(self):
        for code, speed in (
            ("robot.walk(1)", 0.30),
            ("robot.backward(1)", 0.29),
        ):
            with self.subTest(code=code):
                command = parse_robot_program(code)[0]
                expected = (
                    g1_robot._STEP_METERS + g1_robot._STEP_STARTUP_DISTANCE_LOSS_METERS
                ) / speed
                self.assertAlmostEqual(
                    g1_robot._estimated_duration(
                        command,
                        apply_startup_compensation=True,
                    ),
                    expected,
                )

        walk_three_steps = parse_robot_program("robot.walk(3)")[0]
        self.assertAlmostEqual(
            g1_robot._estimated_duration(
                walk_three_steps,
                apply_startup_compensation=True,
            ),
            3 * g1_robot._STEP_METERS / 0.30,
        )

    def test_opposite_step_commands_keep_the_same_nominal_distance_target(self):
        self.assertAlmostEqual(g1_robot._STEP_METERS, 0.345)
        self.assertAlmostEqual(
            g1_robot._ESTIMATED_STEP_SPEEDS_METERS_PER_SECOND["walk"],
            0.30,
        )
        commands = (
            ("walk", 0.4, "walk"),
            ("backward", -0.4, "backward"),
            ("sidestep", 0.2, "left"),
            ("sidestep", -0.2, "right"),
        )
        for steps in (1, 3, 5, 20):
            target_distance = steps * g1_robot._STEP_METERS
            for method, expected_velocity, direction in commands:
                command = (
                    {"method": method, "steps": steps}
                    if method != "sidestep"
                    else {"method": method, "direction": direction, "steps": steps}
                )
                speed = (
                    g1_robot._ESTIMATED_SIDESTEP_SPEEDS_METERS_PER_SECOND[direction]
                    if method == "sidestep"
                    else g1_robot._ESTIMATED_STEP_SPEEDS_METERS_PER_SECOND[method]
                )
                duration = g1_robot._estimated_duration(command)
                vx, vy, _ = g1_robot._command_locomotion_velocity(command)

                self.assertAlmostEqual(
                    duration,
                    target_distance / speed,
                    msg=f"{method} {direction} {steps}",
                )
                self.assertAlmostEqual(
                    (vy if method == "sidestep" else vx),
                    expected_velocity,
                )
                self.assertAlmostEqual(speed * duration, target_distance)

        # Idle-start compensation remains a duration-only transient correction
        # and is applied equally to one-step forward/backward commands.
        for method in ("walk", "backward"):
            command = {"method": method, "steps": 1}
            target = g1_robot._STEP_METERS + g1_robot._STEP_STARTUP_DISTANCE_LOSS_METERS
            speed = g1_robot._ESTIMATED_STEP_SPEEDS_METERS_PER_SECOND[method]
            self.assertAlmostEqual(
                g1_robot._estimated_duration(
                    command,
                    apply_startup_compensation=True,
                ),
                target / speed,
            )

    def test_short_turn_startup_compensation_uses_configured_yaw_acceleration(self):
        turn_5 = parse_robot_program('robot.turn("left", 5)')[0]
        turn_15 = parse_robot_program('robot.turn("left", 15)')[0]
        turn_45 = parse_robot_program('robot.turn("left", 45)')[0]
        ramp_duration = math.sqrt(
            math.radians(5)
            / g1_robot.configured_velocity_slew_limits().yaw_radps2
        )
        self.assertGreater(ramp_duration, g1_robot._estimated_duration(turn_5))
        self.assertAlmostEqual(
            g1_robot._estimated_duration(
                turn_5,
                apply_startup_compensation=True,
            ),
            ramp_duration,
        )
        turn_15_ramp_duration = (
            math.sqrt(
                math.radians(15)
                / g1_robot.configured_velocity_slew_limits().yaw_radps2
            )
        )
        self.assertAlmostEqual(
            g1_robot._estimated_duration(
                turn_15,
                apply_startup_compensation=True,
            ),
            max(g1_robot._estimated_duration(turn_15), turn_15_ramp_duration),
        )
        self.assertAlmostEqual(
            g1_robot._estimated_duration(
                turn_45,
                apply_startup_compensation=True,
            ),
            g1_robot._estimated_duration(turn_45),
        )

    def test_heading_hold_yaw_rate_wraps_angles_and_respects_deadband_and_limit(self):
        self.assertAlmostEqual(
            g1_robot._heading_hold_yaw_rate(0.1, -0.1),
            g1_robot._HEADING_HOLD_MAX_YAW_RATE,
        )
        self.assertAlmostEqual(
            g1_robot._heading_hold_yaw_rate(-math.pi + 0.01, math.pi - 0.01),
            g1_robot._HEADING_HOLD_GAIN * 0.02,
        )
        self.assertEqual(
            g1_robot._heading_hold_yaw_rate(0.0, math.radians(0.5)),
            0.0,
        )

    def test_turn_heading_rate_uses_shortest_wrapped_error_and_angle_tolerance(self):
        self.assertAlmostEqual(
            g1_robot._turn_to_heading_yaw_rate(math.pi / 2, 0.0),
            g1_robot._TURN_COMMAND_RADIANS_PER_SECOND,
        )
        self.assertAlmostEqual(
            g1_robot._turn_to_heading_yaw_rate(math.pi, 0.0, preferred_direction=-1),
            -g1_robot._TURN_COMMAND_RADIANS_PER_SECOND,
        )
        self.assertAlmostEqual(
            g1_robot._turn_to_heading_yaw_rate(-math.pi + 0.05, math.pi - 0.05),
            g1_robot._TURN_HEADING_GAIN * 0.1,
        )
        self.assertEqual(
            g1_robot._turn_to_heading_yaw_rate(0.0, math.radians(1)),
            0.0,
        )

    def test_move_applies_live_imu_heading_correction_and_falls_back_explicitly(self):
        class FakeLocoClient:
            def __init__(self):
                self.velocities = []

            def SetVelocity(self, vx, vy, vyaw, duration):
                self.velocities.append((vx, vy, vyaw))
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        original_stop_state = g1_robot._stop_requested.is_set()
        g1_robot._client = client
        g1_robot._stop_requested.clear()
        clock = [0.0]
        try:
            with patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(
                        g1_robot.time,
                        "sleep",
                        side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
                    ):
                g1_robot._move(
                    0.4,
                    0.0,
                    0.0,
                    0.2,
                    heading_target_rad=0.0,
                    heading_reader=lambda: -0.2,
                )
            self.assertTrue(any(yaw_rate > 0 for _, _, yaw_rate in client.velocities))

            warnings = []
            clock[0] = 0.0
            client.velocities.clear()
            with patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(
                        g1_robot.time,
                        "sleep",
                        side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
                    ):
                g1_robot._move(
                    -0.4,
                    0.0,
                    0.05,
                    0.2,
                    heading_target_rad=0.0,
                    heading_reader=lambda: None,
                    on_heading_feedback_warning=warnings.append,
                )
            self.assertEqual(len(warnings), 1)
            self.assertTrue(any(yaw_rate > 0 for _, _, yaw_rate in client.velocities))

            clock[0] = 0.0
            client.velocities.clear()
            yaws = iter([0.0, 0.0, math.pi / 2])
            with patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(
                        g1_robot.time,
                        "sleep",
                        side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
                    ):
                g1_robot._move(
                    0.0,
                    0.0,
                    0.6,
                    0.5,
                    turn_target_yaw_rad=math.pi / 2,
                    heading_reader=lambda: next(yaws),
                )
            self.assertTrue(any(yaw_rate > 0 for _, _, yaw_rate in client.velocities))
            self.assertEqual(client.velocities[-1], (0.0, 0.0, 0.0))

            clock[0] = 0.0
            client.velocities.clear()
            warnings.clear()
            yaws = iter([0.0, None])
            with patch.object(g1_robot.time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(
                        g1_robot.time,
                        "sleep",
                        side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
                    ):
                g1_robot._move(
                    0.0,
                    0.0,
                    0.6,
                    0.2,
                    turn_target_yaw_rad=math.pi / 2,
                    heading_reader=lambda: next(yaws),
                    on_heading_feedback_warning=warnings.append,
                )
            self.assertEqual(len(warnings), 1)
            self.assertIn("open-loop", warnings[0])
        finally:
            g1_robot._client = original_client
            if original_stop_state:
                g1_robot._stop_requested.set()
            else:
                g1_robot._stop_requested.clear()

    def test_turn_durations_use_recorded_direction_and_angle_response(self):
        samples = (
            ('robot.turn("left", 15)', 8.5),
            ('robot.turn("right", 15)', 9.3),
            ('robot.turn("left", 45)', 43.5),
            ('robot.turn("left", 90)', 91.9),
            ('robot.turn("right", 45)', 49.7),
            ('robot.turn("right", 90)', 91.6),
            ('robot.turn_around_180()', 193.8),
        )
        for code, observed_degrees in samples:
            with self.subTest(code=code):
                command = parse_robot_program(code)[0]
                expected_duration = (
                    math.radians(command["degrees"])
                    / (
                        g1_robot._TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND
                        * observed_degrees
                        / command["degrees"]
                    )
                )
                self.assertAlmostEqual(
                    g1_robot._estimated_duration(command),
                    expected_duration,
                )

    def test_only_right_90_turn_uses_measured_pivot_counter_motion(self):
        right_90 = parse_robot_program('robot.turn("right", 90)')[0]
        left_90 = parse_robot_program('robot.turn("left", 90)')[0]
        right_45 = parse_robot_program('robot.turn("right", 45)')[0]
        self.assertEqual(
            g1_robot._command_locomotion_velocity(right_90),
            (*g1_robot._RIGHT_90_TURN_PIVOT_CORRECTION_VELOCITY, -0.6),
        )
        self.assertEqual(g1_robot._command_locomotion_velocity(left_90), (0.0, 0.0, 0.6))
        self.assertEqual(g1_robot._command_locomotion_velocity(right_45), (0.0, 0.0, -0.6))

    def test_measured_backward_and_left_sidestep_yaw_drift_is_countered(self):
        self.assertEqual(
            g1_robot._command_locomotion_velocity(
                parse_robot_program("robot.backwardtime(5)")[0]
            ),
            (-0.4, 0.0, g1_robot._BACKWARD_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND),
        )
        self.assertEqual(
            g1_robot._command_locomotion_velocity(
                parse_robot_program("robot.backward(5)")[0]
            ),
            (-0.4, 0.0, g1_robot._BACKWARD_STEP_YAW_COMPENSATION_RADIANS_PER_SECOND),
        )
        self.assertEqual(
            g1_robot._command_locomotion_velocity(
                parse_robot_program('robot.sidestep("left", 5)')[0]
            ),
            (
                0.0,
                0.2,
                g1_robot._LEFT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND,
            ),
        )
        self.assertEqual(
            g1_robot._command_locomotion_velocity(
                parse_robot_program('robot.sidestep("right", 5)')[0]
            ),
            (0.0, -0.2, g1_robot._RIGHT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND),
        )

    def test_latest_open_loop_yaw_calibration_covers_each_locomotion_gait(self):
        calibrated_velocities = {
            "robot.walk(3)": (0.4, 0.0, 0.01),
            "robot.backward(3)": (-0.4, 0.0, 0.075),
            "robot.slowwalk(3)": (0.2, 0.0, 0.01),
            "robot.fastwalk(3)": (0.8, 0.0, 0.015),
            "robot.walktime(3)": (0.4, 0.0, 0.01),
            "robot.backwardtime(3)": (-0.4, 0.0, 0.07),
            "robot.slowwalktime(3)": (0.2, 0.0, 0.015),
            "robot.fastwalktime(3)": (0.8, 0.0, 0.015),
            'robot.sidestep("left", 3)': (0.0, 0.2, 0.01),
            'robot.sidestep("right", 3)': (0.0, -0.2, 0.01),
        }
        for code, expected_velocity in calibrated_velocities.items():
            with self.subTest(code=code):
                command = parse_robot_program(code)[0]
                self.assertEqual(
                    g1_robot._command_locomotion_velocity(command),
                    expected_velocity,
                )

    def test_locomotion_dispatch_applies_only_relevant_startup_and_heading_corrections(self):
        moves = []

        def fake_move(*args, **kwargs):
            moves.append((args, kwargs))
            return None, (0.0, 0.0, 0.0)

        original_client = g1_robot._client
        g1_robot._client = object()
        try:
            with patch.object(g1_robot, "_require_locomotion_ready"), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                g1_robot.execute_robot_program("robot.backwardtime(5)")
                g1_robot.execute_robot_program('robot.sidestep("left", 5)')
                g1_robot.execute_robot_program('robot.turn("left", 15)')
                g1_robot.execute_robot_program(
                    'robot.turn("left", 15)\nrobot.turn("left", 45)'
                )
                g1_robot.execute_robot_program("robot.walk(1)")
                g1_robot.execute_robot_program('robot.turn("right", 90)')
                g1_robot.execute_robot_program('robot.turn("left", 90)')
        finally:
            g1_robot._client = original_client

        self.assertEqual(
            moves[0][0][:3],
            (-0.4, 0.0, g1_robot._BACKWARD_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND),
        )
        self.assertEqual(moves[1][0][:3], (0.0, 0.2, 0.01))
        expected_ramp_duration = max(
            g1_robot._estimated_duration(
                parse_robot_program('robot.turn("left", 15)')[0]
            ),
            math.sqrt(
                math.radians(15)
                / g1_robot.configured_velocity_slew_limits().yaw_radps2
            ),
        )
        self.assertAlmostEqual(moves[2][0][3], expected_ramp_duration)
        self.assertAlmostEqual(
            moves[3][0][3],
            g1_robot._estimated_duration(parse_robot_program('robot.turn("left", 15)')[0]),
        )
        self.assertAlmostEqual(
            moves[5][0][3],
            (g1_robot._STEP_METERS + g1_robot._STEP_STARTUP_DISTANCE_LOSS_METERS) / 0.30,
        )
        self.assertEqual(
            moves[6][0][:3],
            (*g1_robot._RIGHT_90_TURN_PIVOT_CORRECTION_VELOCITY, -0.6),
        )
        self.assertAlmostEqual(
            moves[6][0][3],
            math.radians(90)
            / g1_robot._TURN_ESTIMATED_ACTUAL_RADIANS_PER_SECOND_BY_COMMAND[
                ("right", 90)
            ],
        )
        self.assertEqual(moves[7][0][:3], (0.0, 0.0, 0.6))

    def test_imu_assisted_mode_holds_heading_and_reports_open_loop_fallback(self):
        moves = []
        ready_calls = []

        def fake_move(*args, **kwargs):
            moves.append((args, kwargs))
            return None, (0.0, 0.0, 0.0)

        original_client = g1_robot._client
        g1_robot._client = object()
        try:
            with patch.object(g1_robot, "_wait_for_fresh_imu_yaw", return_value=0.75), \
                    patch.object(g1_robot, "_read_fresh_imu_yaw", return_value=0.7), \
                    patch.object(
                        g1_robot,
                        "_require_locomotion_ready",
                        side_effect=lambda **kwargs: ready_calls.append(kwargs),
                    ), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    "robot.walktime(1)",
                    heading_correction_mode="imu_assisted",
                )

            self.assertEqual(ready_calls, [{"keep_low_state_active": True}])
            self.assertEqual(moves[0][1]["heading_target_rad"], 0.75)
            self.assertEqual(moves[0][1]["heading_reader"](), 0.7)
            self.assertNotIn("warnings", result)

            moves.clear()
            ready_calls.clear()
            with patch.object(g1_robot, "_wait_for_fresh_imu_yaw", return_value=1.0), \
                    patch.object(g1_robot, "_read_fresh_imu_yaw", return_value=0.7), \
                    patch.object(
                        g1_robot,
                        "_require_locomotion_ready",
                        side_effect=lambda **kwargs: ready_calls.append(kwargs),
                    ), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    'robot.turn("left", 45)',
                    heading_correction_mode="imu_assisted",
                )
            self.assertEqual(ready_calls, [{"keep_low_state_active": True}])
            self.assertAlmostEqual(
                moves[0][1]["turn_target_yaw_rad"],
                math.atan2(math.sin(1.0 + math.pi / 4), math.cos(1.0 + math.pi / 4)),
            )
            self.assertEqual(moves[0][1]["heading_reader"](), 0.7)
            self.assertNotIn("warnings", result)

            moves.clear()
            ready_calls.clear()
            with patch.object(g1_robot, "_wait_for_fresh_imu_yaw", return_value=None), \
                    patch.object(
                        g1_robot,
                        "_require_locomotion_ready",
                        side_effect=lambda **kwargs: ready_calls.append(kwargs),
                    ), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    'robot.sidestep("left", 5)',
                    heading_correction_mode="imu_assisted",
                )
            self.assertEqual(ready_calls, [{"keep_low_state_active": False}])
            self.assertEqual(moves[0][0][:3], (0.0, 0.2, 0.01))
            self.assertTrue(any("open-loop" in warning for warning in result["warnings"]))

            moves.clear()
            ready_calls.clear()
            with patch.object(g1_robot, "_wait_for_fresh_imu_yaw", return_value=None), \
                    patch.object(
                        g1_robot,
                        "_require_locomotion_ready",
                        side_effect=lambda **kwargs: ready_calls.append(kwargs),
                    ), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    'robot.turn("right", 45)',
                    heading_correction_mode="imu_assisted",
                )
            self.assertEqual(ready_calls, [{"keep_low_state_active": False}])
            self.assertIsNone(moves[0][1]["turn_target_yaw_rad"])
            self.assertEqual(moves[0][0][2], -g1_robot._TURN_COMMAND_RADIANS_PER_SECOND)
            self.assertTrue(any("open-loop" in warning for warning in result["warnings"]))

            moves.clear()
            with patch.object(g1_robot, "_wait_for_fresh_imu_yaw") as wait_for_imu, \
                    patch.object(g1_robot, "_require_locomotion_ready"), \
                    patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program(
                    'robot.sidestep("left", 5)',
                    heading_correction_mode="calibrated_open_loop",
                )
            wait_for_imu.assert_not_called()
            self.assertEqual(moves[0][0][:3], (0.0, 0.2, 0.01))
            self.assertNotIn("warnings", result)
        finally:
            g1_robot._client = original_client

    def test_sidestep_accepts_bounded_step_count_and_dispatches_matching_duration(self):
        for direction in ("left", "right"):
            with self.subTest(direction=direction):
                command = parse_robot_program(f'robot.sidestep("{direction}", 3)')[0]
                self.assertEqual(command["direction"], direction)
                self.assertEqual(command["steps"], 3)
                expected_speed = 0.19 if direction == "left" else 0.12
                self.assertAlmostEqual(
                    g1_robot._estimated_duration(command),
                    3 * g1_robot._STEP_METERS / expected_speed,
                )

        self.assertEqual(parse_robot_program('robot.sidestep("left")')[0]["steps"], 1)
        self.assertEqual(parse_robot_program('robot.sidestep("left", 0)')[0]["steps"], 1)
        self.assertEqual(parse_robot_program('robot.sidestep("right", 99)')[0]["steps"], 20)
        for code in ('robot.sidestep("left", 1.5)',):
            with self.subTest(code=code), self.assertRaises(CommandValidationError):
                parse_robot_program(code)

        class FakeLocoClient:
            def GetFsmId(self):
                return 0, 500

        original_client = g1_robot._client
        g1_robot._client = FakeLocoClient()
        moves = []
        def fake_move(*args, **kwargs):
            moves.append(args)
            return None, (0.0, 0.0, 0.0)
        try:
            with patch.object(g1_robot, "_move", side_effect=fake_move):
                g1_robot.execute_robot_program('robot.sidestep("right", 3)')
        finally:
            g1_robot._client = original_client

        self.assertEqual(
            moves[0][:3],
            (
                0.0,
                -0.2,
                g1_robot._RIGHT_SIDESTEP_YAW_COMPENSATION_RADIANS_PER_SECOND,
            ),
        )
        self.assertAlmostEqual(moves[0][3], 3 * g1_robot._STEP_METERS / 0.12)

    def test_robot_program_dispatches_stand_to_the_sdk_ready_fsm(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_requests = []

            def SetFsmId(self, fsm_id):
                self.fsm_requests.append(fsm_id)
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            result = g1_robot.execute_robot_program("robot.stand()")
        finally:
            g1_robot._client = original_client

        self.assertEqual(client.fsm_requests, [500])
        self.assertEqual(result["commandsExecuted"], 1)

    def test_robot_program_dispatches_posture_transitions_to_sdk_fsms(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_requests = []

            def SetFsmId(self, fsm_id):
                self.fsm_requests.append(fsm_id)
                return 0

        client = FakeLocoClient()
        original_client = g1_robot._client
        g1_robot._client = client
        try:
            result = g1_robot.execute_robot_program(
                "robot.squat_to_stand()\nrobot.lie_to_stand()\nrobot.stand_to_squat()"
            )
        finally:
            g1_robot._client = original_client

        self.assertEqual(client.fsm_requests, [706, 702, 706])
        self.assertEqual(result["commandsExecuted"], 3)

    def test_wait_uses_interruptible_backend_delay(self):
        class FakeLocoClient:
            pass

        original_client = g1_robot._client
        g1_robot._client = FakeLocoClient()
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=False) as wait:
                result = g1_robot.execute_robot_program("robot.wait(2)")
            wait.assert_called_once_with(2.0)
            self.assertEqual(result["commandsExecuted"], 1)
            with patch.object(g1_robot._stop_requested, "wait", return_value=True):
                with self.assertRaisesRegex(HTTPException, "stopped by teacher"):
                    g1_robot.execute_robot_program("robot.wait(2)")
        finally:
            g1_robot._client = original_client

    def test_command_events_are_opt_in_and_include_utc_command_boundaries(self):
        class FakeLocoClient:
            pass

        original_client = g1_robot._client
        g1_robot._client = FakeLocoClient()
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=False):
                default_result = g1_robot.execute_robot_program("robot.wait(1)")
            self.assertNotIn("command_events", default_result)

            with patch.object(g1_robot._stop_requested, "wait", return_value=False):
                result = g1_robot.execute_robot_program(
                    "robot.wait(1)",
                    include_command_events=True,
                )
            self.assertEqual(len(result["command_events"]), 1)
            event = result["command_events"][0]
            self.assertEqual(event["index"], 1)
            self.assertEqual(event["command"], {"method": "wait", "seconds": 1})
            started_at = g1_robot.datetime.fromisoformat(event["started_at"])
            completed_at = g1_robot.datetime.fromisoformat(event["completed_at"])
            self.assertEqual(started_at.utcoffset().total_seconds(), 0)
            self.assertEqual(completed_at.utcoffset().total_seconds(), 0)
            self.assertLessEqual(started_at, completed_at)

            with patch.object(g1_robot._stop_requested, "wait", return_value=False):
                sequence = g1_robot.execute_robot_program(
                    "robot.wait(1)\nrobot.wait(2)",
                    include_command_events=True,
                )
            sequence_events = sequence["command_events"]
            self.assertEqual([item["index"] for item in sequence_events], [1, 2])
            self.assertLessEqual(
                g1_robot.datetime.fromisoformat(sequence_events[0]["completed_at"]),
                g1_robot.datetime.fromisoformat(sequence_events[1]["started_at"]),
            )
        finally:
            g1_robot._client = original_client

    def test_slow_motion_test_command_is_bounded_and_uses_slow_speed(self):
        class FakeLocoClient:
            def GetFsmId(self):
                return 0, 500

            def SetVelocity(self, vx, vy, vyaw, duration):
                return 0

        original_client = g1_robot._client
        g1_robot._client = FakeLocoClient()
        moves = []
        def fake_move(*args, **kwargs):
            moves.append(args)
            return None, (0.0, 0.0, 0.0)
        try:
            with patch.object(g1_robot, "_move", side_effect=fake_move):
                result = g1_robot.execute_robot_program("robot.slowwalktime(0.5)")
        finally:
            g1_robot._client = original_client

        self.assertEqual(result["commandsExecuted"], 1)
        self.assertEqual(
            moves,
            [(0.2, 0.0, g1_robot._SLOWWALK_TIME_YAW_COMPENSATION_RADIANS_PER_SECOND, 0.5)],
        )

    def test_robot_program_dispatches_arm_diagnostics_and_audio_sdks(self):
        class FakeLocoClient:
            def GetFsmId(self):
                return 0, 500

        class FakeArmClient:
            def __init__(self):
                self.actions = []

            def GetActionList(self):
                return 0, {"actions": ["hands up"]}

            def ExecuteAction(self, action_id):
                self.actions.append(action_id)
                return 0

        class FakeAudioClient:
            def __init__(self):
                self.calls = []

            def GetVolume(self):
                return 0, {"volume": 35}

            def TtsMaker(self, text, speaker_id):
                self.calls.append(("TtsMaker", text, speaker_id))
                return 0

            def SetVolume(self, volume):
                self.calls.append(("SetVolume", volume))
                return 0

            def LedControl(self, red, green, blue):
                self.calls.append(("LedControl", red, green, blue))
                return 0

            def PlayStop(self, app_name):
                self.calls.append(("PlayStop", app_name))
                return 0

        original_clients = g1_robot._client, g1_robot._arm_client, g1_robot._audio_client
        arm_client = FakeArmClient()
        audio_client = FakeAudioClient()
        g1_robot._client, g1_robot._arm_client, g1_robot._audio_client = (
            FakeLocoClient(),
            arm_client,
            audio_client,
        )
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=False):
                result = g1_robot.execute_robot_program(
                    'robot.getfsm()\n'
                    'robot.getactions()\n'
                    'robot.arm_action("hands up")\n'
                    'robot.getvolume()\n'
                    'robot.say("Hello, G1", 1)\n'
                    'robot.arm_action("release arm")\n'
                    'robot.setvolume(35)\n'
                    'robot.led(1, 2, 3)\n'
                    'robot.playstop("example")'
                )
        finally:
            g1_robot._client, g1_robot._arm_client, g1_robot._audio_client = original_clients

        self.assertEqual(
            result["results"],
            [
                {"command": "getfsm", "value": 500},
                {"command": "getactions", "value": {"actions": ["hands up"]}},
                {"command": "getvolume", "value": {"volume": 35}},
            ],
        )
        self.assertEqual(
            audio_client.calls,
            [
                ("TtsMaker", "Hello, G1", 1),
                ("SetVolume", 35),
                ("LedControl", 1, 2, 3),
                ("PlayStop", "example"),
            ],
        )
        self.assertEqual(arm_client.actions, [15, 99])
        self.assertEqual(result["commandsExecuted"], 9)

    def test_other_commands_run_while_held_arm_gesture_waits_to_return_down(self):
        command_order = []

        class FakeLocoClient:
            def GetFsmId(self):
                command_order.append("getfsm")
                return 0, 500

        class FakeArmClient:
            def __init__(self):
                self.actions = []

            def ExecuteAction(self, action_id):
                command_order.append(f"arm:{action_id}")
                self.actions.append(action_id)
                return 0

        class FakeTimer:
            instance = None

            def __init__(self, _delay, callback):
                self.callback = callback
                self.cancelled = False
                FakeTimer.instance = self

            def start(self):
                pass

            def cancel(self):
                self.cancelled = True

            def join(self):
                pass

        class FakeEvent:
            def __init__(self):
                self.is_set = False

            def wait(self):
                if not self.is_set and not FakeTimer.instance.cancelled:
                    FakeTimer.instance.callback()
                return self.is_set

            def set(self):
                self.is_set = True

        arm_client = FakeArmClient()
        with patch.object(g1_robot, "_client", FakeLocoClient()), patch.object(
            g1_robot, "_arm_client", arm_client
        ), patch.object(
            g1_robot, "_legacy_arm_action_run_times", return_value={"hands up": 0.01}
        ), patch.object(
            g1_robot._stop_requested, "wait", return_value=False
        ), patch.object(g1_robot.threading, "Timer", FakeTimer), patch.object(
            g1_robot.threading, "Event", FakeEvent
        ):
            result = g1_robot.execute_robot_program(
                'robot.arm_action("hands up")\n'
                'robot.getfsm()'
            )

        self.assertEqual(arm_client.actions, [15, 99])
        self.assertEqual(command_order, ["arm:15", "getfsm", "arm:99"])
        self.assertEqual(result["commandsExecuted"], 2)

    def test_locomotion_is_not_sent_until_g1_is_in_ready_fsm(self):
        class FakeLocoClient:
            def __init__(self):
                self.velocity_calls = []
                self.fsm_checks = 0

            def GetFsmId(self):
                self.fsm_checks += 1
                return 0, 706

            def SetVelocity(self, vx, vy, vyaw, duration):
                self.velocity_calls.append((vx, vy, vyaw, duration))
                return 0

        class FakeArmClient:
            def __init__(self):
                self.actions = []

            def ExecuteAction(self, action_id):
                self.actions.append(action_id)
                return 0

        original_clients = g1_robot._client, g1_robot._arm_client
        client, arm_client = FakeLocoClient(), FakeArmClient()
        g1_robot._client, g1_robot._arm_client = client, arm_client
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=False) as wait, patch.object(
                g1_robot, "_move"
            ) as move:
                with self.assertRaisesRegex(HTTPException, "FSM 706, not walking-ready FSM 500"):
                    g1_robot.execute_robot_program('robot.arm_action("hands up")\nrobot.walk(1)')
            self.assertEqual(arm_client.actions, [15, 99])
            self.assertEqual(
                [call.args[0] for call in wait.call_args_list],
                [g1_robot._legacy_arm_action_run_times()["hands up"]],
            )
            self.assertEqual(client.fsm_checks, 1)
            move.assert_not_called()
            self.assertEqual(client.velocity_calls, [])
        finally:
            g1_robot._client, g1_robot._arm_client = original_clients

    def test_calibration_preparation_stands_and_waits_for_walking_ready_fsm(self):
        class FakeLocoClient:
            def __init__(self):
                self.responses = [(0, 706), (0, 706), (0, 500), (0, 500)]
                self.fsm_requests = []

            def GetFsmId(self):
                return self.responses.pop(0)

            def SetFsmId(self, fsm_id):
                self.fsm_requests.append(fsm_id)
                return 0

        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=False) as wait, patch.object(
                g1_robot, "_move", return_value=(None, (0.0, 0.0, 0.0))
            ) as move:
                result = g1_robot.execute_robot_program(
                    "robot.walktime(0.1)",
                    prepare_locomotion=True,
                )

            self.assertEqual(client.fsm_requests, [500])
            self.assertEqual(len(client.responses), 0)
            self.assertEqual(result["commandsExecuted"], 1)
            self.assertEqual(wait.call_args_list[0].args, (0.1,))
            move.assert_called_once()
        finally:
            g1_robot._client = original_client

    def test_calibration_preparation_stop_prevents_locomotion_command(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_requests = []

            def GetFsmId(self):
                return 0, 706

            def SetFsmId(self, fsm_id):
                self.fsm_requests.append(fsm_id)
                return 0

        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=True), patch.object(
                g1_robot._stop_requested, "is_set", side_effect=(False, True)
            ), patch.object(g1_robot, "_move") as move:
                with self.assertRaisesRegex(HTTPException, "stopped before the walking-ready state"):
                    g1_robot.execute_robot_program(
                        "robot.walktime(0.1)",
                        prepare_locomotion=True,
                    )

            self.assertEqual(client.fsm_requests, [500])
            move.assert_not_called()
        finally:
            g1_robot._client = original_client

    def test_calibration_preparation_timeout_prevents_locomotion_command(self):
        class FakeLocoClient:
            def __init__(self):
                self.fsm_requests = []

            def GetFsmId(self):
                return 0, 706

            def SetFsmId(self, fsm_id):
                self.fsm_requests.append(fsm_id)
                return 0

        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            with patch.object(g1_robot.time, "monotonic", side_effect=(0, 21)), patch.object(
                g1_robot._stop_requested, "wait", return_value=False
            ), patch.object(g1_robot, "_move") as move:
                with self.assertRaisesRegex(HTTPException, "did not reach walking-ready FSM 500"):
                    g1_robot.execute_robot_program(
                        "robot.walktime(0.1)",
                        prepare_locomotion=True,
                    )

            self.assertEqual(client.fsm_requests, [500])
            move.assert_not_called()
        finally:
            g1_robot._client = original_client

    def test_locomotion_fsm_probe_retries_one_sdk_timeout_before_allowing_motion(self):
        class FakeLocoClient:
            def __init__(self):
                self.responses = [(3104, None), (0, 500)]

            def GetFsmId(self):
                return self.responses.pop(0)

        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            with patch.object(g1_robot.time, "sleep") as sleep, patch.object(
                g1_robot, "_move", return_value=(None, (0.0, 0.0, 0.0))
            ) as move:
                result = g1_robot.execute_robot_program("robot.walktime(0.1)")
            sleep.assert_called_once_with(0.1)
            self.assertEqual(client.responses, [])
            self.assertEqual(result["commandsExecuted"], 1)
            move.assert_called_once()
        finally:
            g1_robot._client = original_client

    def test_locomotion_remains_blocked_after_repeated_sdk_fsm_timeouts(self):
        class FakeLocoClient:
            def __init__(self):
                self.calls = 0

            def GetFsmId(self):
                self.calls += 1
                return 3104, None

        original_client = g1_robot._client
        client = FakeLocoClient()
        g1_robot._client = client
        try:
            with patch.object(g1_robot.time, "sleep"), patch.object(g1_robot, "_move") as move:
                with self.assertRaises(HTTPException) as raised:
                    g1_robot.execute_robot_program("robot.walktime(0.1)")
            self.assertEqual(client.calls, 2)
            self.assertEqual(raised.exception.status_code, 502)
            self.assertIn("timed out twice", raised.exception.detail)
            self.assertIn("no locomotion command was sent", raised.exception.detail)
            move.assert_not_called()
        finally:
            g1_robot._client = original_client

    def test_stop_during_arm_action_spacing_does_not_claim_to_cancel_arm(self):
        class FakeLocoClient:
            def StopMove(self):
                return 0

        class FakeArmClient:
            def ExecuteAction(self, action_id):
                return 0

        original_clients = g1_robot._client, g1_robot._arm_client
        g1_robot._client, g1_robot._arm_client = FakeLocoClient(), FakeArmClient()
        try:
            with patch.object(g1_robot._stop_requested, "wait", return_value=True):
                with self.assertRaisesRegex(HTTPException, "no verified way to cancel the active arm motion"):
                    g1_robot.execute_robot_program('robot.arm_action("hands up")')
        finally:
            g1_robot._client, g1_robot._arm_client = original_clients

    def test_robot_program_logs_validated_command_outcomes(self):
        class FakeLocoClient:
            def SetFsmId(self, fsm_id):
                return 0

        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "session.jsonl"
            log_path.touch(mode=0o600)
            original_client = g1_robot._client
            g1_robot._client = FakeLocoClient()
            try:
                with patch.object(g1_robot, "_connection_log_path", log_path):
                    result = g1_robot.execute_robot_program("robot.stand()")
            finally:
                g1_robot._client = original_client

            events = [json.loads(line) for line in log_path.read_text().splitlines()]
            self.assertEqual(result["status"], "completed")
            self.assertEqual(
                [event["event"] for event in events],
                ["program_started", "command_started", "command_completed", "program_completed"],
            )
            self.assertEqual(events[1]["command"], {"method": "stand"})

    def test_robot_loop_does_not_sync_storage_between_commands(self):
        class FakeLocoClient:
            def SetFsmId(self, fsm_id):
                return 0

        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "session.jsonl"
            log_path.touch(mode=0o600)
            original_client = g1_robot._client
            g1_robot._client = FakeLocoClient()
            try:
                with patch.object(g1_robot, "_connection_log_path", log_path), patch.object(
                    g1_robot.os, "fsync"
                ) as sync_storage:
                    result = g1_robot.execute_robot_program(
                        "for _ in range(3):\n    robot.stand()"
                    )
            finally:
                g1_robot._client = original_client

            events = [json.loads(line) for line in log_path.read_text().splitlines()]
            self.assertEqual(result["commandsExecuted"], 3)
            self.assertEqual(sync_storage.call_count, 2)
            self.assertEqual(
                [event["event"] for event in events],
                [
                    "program_started",
                    "command_started",
                    "command_completed",
                    "command_started",
                    "command_completed",
                    "command_started",
                    "command_completed",
                    "program_completed",
                ],
            )

    def test_stand_reports_sdk_transition_error(self):
        class FakeLocoClient:
            def SetFsmId(self, fsm_id):
                return 3102

        original_client = g1_robot._client
        g1_robot._client = FakeLocoClient()
        try:
            with self.assertRaises(HTTPException) as raised:
                g1_robot.execute_robot_program("robot.stand()")
            self.assertEqual(raised.exception.status_code, 502)
            self.assertIn("Start failed with code 3102", raised.exception.detail)
        finally:
            g1_robot._client = original_client

    def test_low_state_subscriber_offloads_processing_to_bounded_callback_queue(self):
        class FakeSubscriber:
            def __init__(self, topic, message_type):
                self.topic = topic
                self.message_type = message_type
                self.init_args = None
                self.closed = False

            def Init(self, *args):
                self.init_args = args

            def Close(self):
                self.closed = True

        package_names = (
            "unitree_sdk2py",
            "unitree_sdk2py.core",
            "unitree_sdk2py.idl",
            "unitree_sdk2py.idl.unitree_hg",
            "unitree_sdk2py.idl.unitree_hg.msg",
        )
        modules = {}
        for name in package_names:
            module = types.ModuleType(name)
            module.__path__ = []
            modules[name] = module
        channel_module = types.ModuleType("unitree_sdk2py.core.channel")
        channel_module.ChannelSubscriber = FakeSubscriber
        low_state_module = types.ModuleType("unitree_sdk2py.idl.unitree_hg.msg.dds_")
        low_state_module.LowState_ = object
        modules.update({
            channel_module.__name__: channel_module,
            low_state_module.__name__: low_state_module,
        })
        original_state = (
            g1_robot._client,
            g1_robot._low_state_subscriber,
            g1_robot._low_state_subscription_attempted,
        )
        try:
            g1_robot._client = object()
            g1_robot._low_state_subscriber = None
            g1_robot._low_state_subscription_attempted = False
            with patch.dict(sys.modules, modules):
                g1_robot.robot_low_state()
            subscriber = g1_robot._low_state_subscriber
            self.assertEqual(subscriber.topic, "rt/lowstate")
            self.assertEqual(subscriber.message_type, object)
            self.assertEqual(subscriber.init_args, (g1_robot._low_state_cache.update, 10))
            g1_robot.stop_low_state_subscriber()
            self.assertTrue(subscriber.closed)
        finally:
            (
                g1_robot._client,
                g1_robot._low_state_subscriber,
                g1_robot._low_state_subscription_attempted,
            ) = original_state

    def test_locomotion_closes_low_state_subscriber_before_fsm_and_velocity(self):
        events = []

        class FakeSubscriber:
            def Close(self):
                events.append("subscriber_closed")

        class FakeLocoClient:
            def GetFsmId(self):
                events.append("fsm_probe")
                return 0, 500

            def SetVelocity(self, *velocity):
                events.append("velocity")
                return 0

        original_state = (
            g1_robot._client,
            g1_robot._low_state_subscriber,
            g1_robot._low_state_subscription_attempted,
        )
        try:
            g1_robot._client = FakeLocoClient()
            g1_robot._low_state_subscriber = FakeSubscriber()
            g1_robot._low_state_subscription_attempted = True
            g1_robot._require_locomotion_ready()
            g1_robot._move(0.0, 0.0, 0.0, 0.0)
            self.assertEqual(events, ["subscriber_closed", "fsm_probe", "velocity"])
        finally:
            (
                g1_robot._client,
                g1_robot._low_state_subscriber,
                g1_robot._low_state_subscription_attempted,
            ) = original_state

    def test_connect_does_not_start_low_state_subscriber(self):
        class FakeLocoClient:
            def SetTimeout(self, timeout):
                pass

            def Init(self):
                return 0

            def GetFsmId(self):
                return 0, 500

        class FakeClient:
            def SetTimeout(self, timeout):
                pass

            def Init(self):
                return 0

        package_names = (
            "unitree_sdk2py",
            "unitree_sdk2py.core",
            "unitree_sdk2py.g1",
            "unitree_sdk2py.g1.loco",
            "unitree_sdk2py.g1.arm",
            "unitree_sdk2py.g1.audio",
        )
        modules = {}
        for name in package_names:
            module = types.ModuleType(name)
            module.__path__ = []
            modules[name] = module
        channel_module = types.ModuleType("unitree_sdk2py.core.channel")
        channel_module.ChannelFactoryInitialize = lambda domain, interface: None
        loco_module = types.ModuleType("unitree_sdk2py.g1.loco.g1_loco_client")
        loco_module.LocoClient = FakeLocoClient
        arm_module = types.ModuleType("unitree_sdk2py.g1.arm.g1_arm_action_client")
        arm_module.G1ArmActionClient = FakeClient
        audio_module = types.ModuleType("unitree_sdk2py.g1.audio.g1_audio_client")
        audio_module.AudioClient = FakeClient
        modules.update({
            channel_module.__name__: channel_module,
            loco_module.__name__: loco_module,
            arm_module.__name__: arm_module,
            audio_module.__name__: audio_module,
        })
        original_state = (
            g1_robot._client,
            g1_robot._arm_client,
            g1_robot._audio_client,
            g1_robot._connected_interface,
            g1_robot._connection_log_path,
        )
        try:
            with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
                os.environ, {"G1_DATA_DIR": temp_dir}
            ), patch.dict(sys.modules, modules), patch.object(
                g1_robot, "distance_sensor_status", return_value={}
            ), patch.object(
                g1_robot, "_start_low_state_subscriber", side_effect=AssertionError("unexpected LowState startup")
            ):
                result = g1_robot.connect_robot("eth0")
            self.assertEqual(result["status"], "connected")
            self.assertNotIn("lowStateTelemetry", result)
        finally:
            (
                g1_robot._client,
                g1_robot._arm_client,
                g1_robot._audio_client,
                g1_robot._connected_interface,
                g1_robot._connection_log_path,
            ) = original_state

    def test_sdk_probe_3102_keeps_connection_closed_before_motion_dispatch(self):
        class FakeLocoClient:
            def SetTimeout(self, timeout):
                pass

            def Init(self):
                return 0

            def GetFsmId(self):
                return 3102, 0

        def unexpected_client():
            self.fail("The SDK probe must pass before other physical clients are initialized.")

        package_names = (
            "unitree_sdk2py",
            "unitree_sdk2py.core",
            "unitree_sdk2py.g1",
            "unitree_sdk2py.g1.loco",
            "unitree_sdk2py.g1.arm",
            "unitree_sdk2py.g1.audio",
        )
        modules = {}
        for name in package_names:
            module = types.ModuleType(name)
            module.__path__ = []
            modules[name] = module
        channel_module = types.ModuleType("unitree_sdk2py.core.channel")
        channel_module.ChannelFactoryInitialize = lambda domain, interface: None
        loco_module = types.ModuleType("unitree_sdk2py.g1.loco.g1_loco_client")
        loco_module.LocoClient = FakeLocoClient
        arm_module = types.ModuleType("unitree_sdk2py.g1.arm.g1_arm_action_client")
        arm_module.G1ArmActionClient = unexpected_client
        audio_module = types.ModuleType("unitree_sdk2py.g1.audio.g1_audio_client")
        audio_module.AudioClient = unexpected_client
        modules.update({
            channel_module.__name__: channel_module,
            loco_module.__name__: loco_module,
            arm_module.__name__: arm_module,
            audio_module.__name__: audio_module,
        })
        original_clients = (
            g1_robot._client,
            g1_robot._arm_client,
            g1_robot._audio_client,
            g1_robot._connected_interface,
            g1_robot._connection_log_path,
        )
        try:
            with tempfile.TemporaryDirectory() as temp_dir, patch.dict(
                os.environ, {"G1_DATA_DIR": temp_dir}
            ), patch.dict(sys.modules, modules):
                with self.assertRaises(HTTPException) as raised:
                    g1_robot.connect_robot("eth0")
                self.assertEqual(raised.exception.status_code, 502)
                self.assertIn("RPC probe failed with code 3102", raised.exception.detail)
                self.assertFalse(g1_robot.robot_status()["sdkAvailable"])
                with self.assertRaisesRegex(HTTPException, "Connect the G1 SDK"):
                    g1_robot.execute_robot_program("robot.walk(1)")
        finally:
            (
                g1_robot._client,
                g1_robot._arm_client,
                g1_robot._audio_client,
                g1_robot._connected_interface,
                g1_robot._connection_log_path,
            ) = original_clients

    def test_locomotion_fsm_probe_is_read_only_and_reports_timeout_codes(self):
        class FakeLocoClient:
            def __init__(self, response):
                self.response = response
                self.calls = []

            def GetFsmId(self):
                self.calls.append("GetFsmId")
                return self.response

        client = FakeLocoClient((0, 500))
        with patch.object(g1_robot, "_client", client):
            probe = g1_robot.probe_locomotion_fsm()
        self.assertEqual(probe["status"], "ok")
        self.assertEqual(probe["fsm_id"], 500)
        self.assertEqual(client.calls, ["GetFsmId"])

        timed_out_client = FakeLocoClient((3104, None))
        with patch.object(g1_robot, "_client", timed_out_client):
            timed_out_probe = g1_robot.probe_locomotion_fsm()
        self.assertEqual(timed_out_probe["status"], "error")
        self.assertEqual(timed_out_probe["error_code"], 3104)
        self.assertEqual(timed_out_client.calls, ["GetFsmId"])


if __name__ == "__main__":
    unittest.main()
