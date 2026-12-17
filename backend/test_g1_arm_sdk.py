import unittest
import os
import sys
import types
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

try:
    from .g1_arm_sdk import (
        ARM_ENABLE_WEIGHT_INDEX,
        ARM_JOINT_NAMES,
        ARM_JOINT_LIMITS,
        ARM_MOTOR_INDICES,
        CONTROL_PERIOD_SECONDS,
        G1ArmSdkController,
        G1ArmSdkError,
        MAX_JOINT_SPEED_RAD_PER_SECOND,
        WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
        WAIST_YAW_JOINT_LIMITS,
        WAIST_YAW_JOINT_NAME,
        WAIST_YAW_MOTOR_INDEX,
        create_unitree_g1_arm_sdk,
        is_arm_target_collision_free,
        validate_arm_target,
        validate_arm_transition_collision_free,
        validate_waist_yaw_target,
    )
except ImportError:
    from g1_arm_sdk import (
        ARM_ENABLE_WEIGHT_INDEX,
        ARM_JOINT_NAMES,
        ARM_JOINT_LIMITS,
        ARM_MOTOR_INDICES,
        CONTROL_PERIOD_SECONDS,
        G1ArmSdkController,
        G1ArmSdkError,
        MAX_JOINT_SPEED_RAD_PER_SECOND,
        WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
        WAIST_YAW_JOINT_LIMITS,
        WAIST_YAW_JOINT_NAME,
        WAIST_YAW_MOTOR_INDEX,
        create_unitree_g1_arm_sdk,
        is_arm_target_collision_free,
        validate_arm_target,
        validate_arm_transition_collision_free,
        validate_waist_yaw_target,
    )


class FakeMotor:
    def __init__(self):
        self.q = 0.0
        self.dq = 0.0
        self.tau = 0.0
        self.kp = 0.0
        self.kd = 0.0


class FakeMessage:
    def __init__(self):
        self.motor_cmd = [FakeMotor() for _ in range(35)]
        self.crc = 0


class FakePublisher:
    def __init__(self):
        self.messages = []

    def Write(self, message, timeout=None):
        self.messages.append(message)
        return True


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def available_state(positions=None):
    positions = positions or [0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
    motors = [{"q": 0.0, "dq": 0.0, "tau_est": 0.0} for _ in range(35)]
    for index, position in zip(ARM_MOTOR_INDICES, positions):
        motors[index]["q"] = position
    return {"status": "available", "age_ms": 10, "motor_state": motors}


class G1ArmSdkTests(unittest.TestCase):
    def make_controller(self, state=None, max_joint_speed=MAX_JOINT_SPEED_RAD_PER_SECOND):
        clock = FakeClock()
        publisher = FakePublisher()
        controller = G1ArmSdkController(
            lambda: available_state() if state is None else state,
            publisher,
            FakeMessage,
            type("FakeCrc", (), {"Crc": staticmethod(lambda message: 123)}),
            monotonic=clock.monotonic,
            sleep=clock.sleep,
            max_joint_speed=max_joint_speed,
        )
        return controller, publisher

    def test_target_requires_ten_finite_positions_inside_workspace(self):
        target = [0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
        self.assertEqual(validate_arm_target(target), tuple(target))
        with self.assertRaisesRegex(G1ArmSdkError, "exactly 10"):
            validate_arm_target(target[:9])
        target[1] = float("nan")
        with self.assertRaisesRegex(G1ArmSdkError, "finite"):
            validate_arm_target(target)
        target[1] = ARM_JOINT_LIMITS[1][1] + 0.1
        with self.assertRaisesRegex(G1ArmSdkError, "between"):
            validate_arm_target(target)
        target = [0.0, 0.0, 0.0, -0.9, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
        self.assertEqual(validate_arm_target(target), tuple(target))
        target[3] = ARM_JOINT_LIMITS[3][0] - 0.1
        with self.assertRaisesRegex(G1ArmSdkError, "between"):
            validate_arm_target(target)

    def test_self_collision_guard_rejects_body_intersection_and_keeps_default_clear(self):
        body_intersection = [-1.36, -1.21, -0.25, 0.96, -1.42, 0.35, -0.18, 0, 0.87, 0]
        default_pose = [0.35, 0.18, 0, 0.87, 0, 0.35, -0.18, 0, 0.87, 0]

        self.assertFalse(is_arm_target_collision_free(body_intersection))
        self.assertTrue(is_arm_target_collision_free(default_pose))

    def test_self_collision_guard_checks_hands_against_leg_and_foot_geometry(self):
        hand_crossing_legs = [
            -1.2425643317052442, 0.43168739940999457, 1.9150288996841822, 0.8978247753019948, 0.04666037794366229,
            -0.0037377976996149087, -1.1211095783913179, 1.3821180823846206, -0.10928177281180973, 0.9551756851816422,
        ]

        self.assertFalse(is_arm_target_collision_free(hand_crossing_legs))

    def test_self_collision_guard_rejects_paths_between_safe_endpoint_poses(self):
        from_target = [
            -0.17891647942317634, 0.7832003372370964, -2.5735696745105088, 1.0595697944315148, 0.47518926996689537,
            -3.059084550838359, -1.0487398433068302, 0.47218023349717253, 1.2725484295984726, 0.21968290555619818,
        ]
        to_target = [
            0.23076100851539527, 0.19395108373314152, 0.36345297200605264, 0.6665399100219829, -1.8034540817959437,
            2.616664731465187, 0.08024796119467359, -1.8717916784500703, 0.9219647385308516, 1.0678073388821914,
        ]

        self.assertTrue(is_arm_target_collision_free(from_target))
        self.assertTrue(is_arm_target_collision_free(to_target))
        with self.assertRaisesRegex(G1ArmSdkError, "transition passes through"):
            validate_arm_transition_collision_free(from_target, to_target)

    def test_hand_to_upper_arm_overlap_is_rejected(self):
        hand_crossing_opposite_upper_arm = [
            2.444654100167196, -1.357997771371102, -1.182390462980459, 0.8556413643625258, -1.8842802947583142,
            -0.16604699323537275, 0.0692323958499057, 0.7196150483064714, -0.3872138996944823, 0.6641096405195701,
        ]

        self.assertFalse(is_arm_target_collision_free(hand_crossing_opposite_upper_arm))

    def test_intentional_hand_to_hand_contact_is_allowed_by_arm_collision_guard(self):
        hands_together = [
            -0.06531402468681335, 0.022782012820243835, -0.3835311532020569,
            -0.4140309989452362, -0.8966357707977295,
            -0.12307799607515335, -0.04254399985074997, 0.46806788444519043,
            -0.5127930045127869, -1.5092933177947998,
        ]

        self.assertTrue(is_arm_target_collision_free(hands_together, 0.0009776083752512932))

    def test_arm_sdk_limits_match_the_bundled_g1_23dof_urdf(self):
        urdf_path = Path(__file__).resolve().parent.parent / "g1_23dof.urdf.txt"
        root = ET.parse(urdf_path).getroot()
        urdf_limits = {
            joint.attrib["name"]: (
                float(joint.find("limit").attrib["lower"]),
                float(joint.find("limit").attrib["upper"]),
            )
            for joint in root.findall("joint")
            if joint.attrib.get("name") in ARM_JOINT_NAMES
        }

        self.assertEqual(len(urdf_limits), len(ARM_JOINT_NAMES))
        self.assertEqual(
            tuple(urdf_limits[name] for name in ARM_JOINT_NAMES),
            ARM_JOINT_LIMITS,
        )
        waist_joint = next(
            joint for joint in root.findall("joint")
            if joint.attrib.get("name") == WAIST_YAW_JOINT_NAME
        )
        self.assertEqual(
            (
                float(waist_joint.find("limit").attrib["lower"]),
                float(waist_joint.find("limit").attrib["upper"]),
            ),
            WAIST_YAW_JOINT_LIMITS,
        )
        self.assertEqual(float(waist_joint.find("limit").attrib["velocity"]), 32.0)
        self.assertLessEqual(
            WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
            float(waist_joint.find("limit").attrib["velocity"]),
        )

    def test_waist_yaw_target_is_validated_and_published_with_arm_motion(self):
        controller, publisher = self.make_controller(max_joint_speed=60.0)
        target = [0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
        self.assertEqual(WAIST_YAW_MAX_SPEED_RAD_PER_SECOND, 30.0)
        self.assertEqual(validate_waist_yaw_target(0.4), 0.4)
        with self.assertRaisesRegex(G1ArmSdkError, "between"):
            validate_waist_yaw_target(WAIST_YAW_JOINT_LIMITS[1] + 0.1)

        duration = controller.move_to(target, waist_yaw_rad=0.4)
        self.assertGreaterEqual(
            duration,
            0.4 * 1.5 / WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
        )

        waist_commands = [
            message.motor_cmd[WAIST_YAW_MOTOR_INDEX]
            for message in publisher.messages
        ]
        self.assertEqual(waist_commands[-1].q, 0.4)
        self.assertEqual(waist_commands[-1].kp, 60.0)
        self.assertTrue(all(
            abs(current.q - previous.q) <= WAIST_YAW_MAX_SPEED_RAD_PER_SECOND * CONTROL_PERIOD_SECONDS + 1e-6
            for previous, current in zip(waist_commands, waist_commands[1:])
        ))

    def test_publishes_only_arm_motors_and_uses_enable_weight_sentinel(self):
        controller, publisher = self.make_controller()
        target = [0.1, 0.1, 0.1, 0.9, 0.1, 0.1, 0.1, 0.1, 0.9, 0.1]
        controller.move_to(target)
        message = publisher.messages[-1]
        self.assertEqual(message.crc, 123)
        self.assertEqual(
            [message.motor_cmd[index].q for index in ARM_MOTOR_INDICES],
            target,
        )
        self.assertEqual(message.motor_cmd[ARM_ENABLE_WEIGHT_INDEX].q, 1.0)
        self.assertEqual(message.motor_cmd[20].kp, 0.0)
        self.assertEqual(message.motor_cmd[12].kp, 0.0)

    def test_move_interpolation_obeys_configured_speed_and_release_ramps_weight(self):
        controller, publisher = self.make_controller()
        target = [0.3, 0.3, 0.3, 1.1, 0.3, 0.3, -0.3, 0.3, 1.1, 0.3]
        duration = controller.move_to(target)
        arm_commands = [
            [message.motor_cmd[index].q for index in ARM_MOTOR_INDICES]
            for message in publisher.messages
        ]
        self.assertEqual(MAX_JOINT_SPEED_RAD_PER_SECOND, 30.0)
        self.assertEqual(CONTROL_PERIOD_SECONDS, 1 / 250)
        self.assertGreaterEqual(duration, 0.3 / MAX_JOINT_SPEED_RAD_PER_SECOND)
        self.assertGreaterEqual(len(arm_commands), 4)
        self.assertTrue(all(
            abs(current - previous) <= MAX_JOINT_SPEED_RAD_PER_SECOND * CONTROL_PERIOD_SECONDS + 1e-6
            for previous_positions, current_positions in zip(arm_commands, arm_commands[1:])
            for previous, current in zip(previous_positions, current_positions)
        ))

        controller.release()
        weights = [message.motor_cmd[ARM_ENABLE_WEIGHT_INDEX].q for message in publisher.messages]
        self.assertEqual(weights[-1], 0.0)
        self.assertTrue(all(0.0 <= weight <= 1.0 for weight in weights))
        self.assertFalse(any(
            message.motor_cmd[index].kp != 0.0
            for message in publisher.messages[-1:]
            for index in (0, 12, 20, 27, 28, 30)
        ))

    def test_smoothstep_profile_accelerates_and_decelerates_but_recorded_profile_is_linear(self):
        target = [0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
        target[0] = 0.5

        smooth_controller, smooth_publisher = self.make_controller()
        smooth_controller.move_to(target, duration_seconds=0.2)
        smooth_positions = [
            message.motor_cmd[ARM_MOTOR_INDICES[0]].q
            for message in smooth_publisher.messages
        ]
        smooth_steps = [
            current - previous
            for previous, current in zip(smooth_positions, smooth_positions[1:])
        ]
        self.assertLess(smooth_steps[0], smooth_steps[1])
        self.assertLess(smooth_steps[-1], smooth_steps[-2])
        self.assertAlmostEqual(smooth_positions[-1], target[0])

        linear_controller, linear_publisher = self.make_controller()
        linear_controller.move_to(target, duration_seconds=0.2, profile="recorded_linear")
        linear_positions = [
            message.motor_cmd[ARM_MOTOR_INDICES[0]].q
            for message in linear_publisher.messages
        ]
        linear_steps = [
            current - previous
            for previous, current in zip(linear_positions, linear_positions[1:])
        ]
        self.assertAlmostEqual(linear_steps[0], linear_steps[-1])

    def test_smoothstep_duration_accounts_for_its_higher_peak_speed(self):
        controller, publisher = self.make_controller()
        target = [0.3, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
        with self.assertRaisesRegex(G1ArmSdkError, "at least"):
            controller.move_to(target, duration_seconds=0.01)
        self.assertEqual(publisher.messages, [])
        self.assertEqual(
            controller.move_to(target, duration_seconds=0.01, profile="recorded_linear"),
            3 * CONTROL_PERIOD_SECONDS,
        )

    def test_recorded_profile_calls_sample_callback_at_control_rate(self):
        controller, publisher = self.make_controller()
        target = [0.2, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0]
        samples = []

        duration = controller.move_to(
            target,
            duration_seconds=0.02,
            profile="recorded_linear",
            on_tick=lambda positions: samples.append(tuple(positions)),
        )

        self.assertEqual(duration, 5 * CONTROL_PERIOD_SECONDS)
        self.assertEqual(len(samples), 5)
        for index, sample in enumerate(samples):
            self.assertAlmostEqual(sample[0], target[0] * (index + 1) / 5)
        self.assertEqual(len(publisher.messages), 6)

    @unittest.skipUnless(
        os.environ.get("UNI_EDU_RUCKIG_WORKER")
        and Path(os.environ["UNI_EDU_RUCKIG_WORKER"]).is_file(),
        "Build the native Ruckig worker and set UNI_EDU_RUCKIG_WORKER to run this test.",
    )
    def test_ruckig_profile_executes_validated_samples_at_sdk_rate(self):
        start = [
            0.35, 0.18, 0.0, 0.87, 0.0,
            0.35, -0.18, 0.0, 0.87, 0.0,
        ]
        controller, publisher = self.make_controller(state=available_state(start))
        target = list(start)
        target[0] = 0.5

        duration = controller.move_to(
            target,
            duration_seconds=0.5,
            profile="ruckig",
            max_velocity_rad_s=2.0,
            max_acceleration_rad_s2=4.0,
            max_jerk_rad_s3=12.0,
        )

        self.assertGreaterEqual(duration, 0.5)
        positions = [
            message.motor_cmd[ARM_MOTOR_INDICES[0]].q
            for message in publisher.messages
        ]
        self.assertAlmostEqual(positions[-1], target[0], places=7)
        self.assertTrue(all(
            abs(current - previous) <= 2.0 * CONTROL_PERIOD_SECONDS + 1e-5
            for previous, current in zip(positions, positions[1:])
        ))

    def test_move_to_honors_a_slower_requested_duration_and_rejects_an_unsafe_short_one(self):
        controller, publisher = self.make_controller()
        target = [0.3, 0.3, 0.3, 1.1, 0.3, 0.3, -0.3, 0.3, 1.1, 0.3]
        with self.assertRaisesRegex(G1ArmSdkError, "at least"):
            controller.move_to(target, duration_seconds=0.005)
        self.assertEqual(publisher.messages, [])

        duration = controller.move_to(target, duration_seconds=2.0)
        self.assertEqual(duration, 2.0)
        self.assertEqual(len(publisher.messages), 501)

    def test_hold_republishes_target_and_keeps_arm_sdk_enabled(self):
        controller, publisher = self.make_controller()
        target = [0.2, 0.3, 0.1, 0.9, 0.2, 0.2, -0.3, 0.1, 0.9, -0.2]
        controller.move_to(target)
        before_hold = len(publisher.messages)
        controller.hold(target, 0.1)
        hold_messages = publisher.messages[before_hold:]
        self.assertEqual(len(hold_messages), 25)
        self.assertTrue(all(
            message.motor_cmd[ARM_ENABLE_WEIGHT_INDEX].q == 1.0
            for message in hold_messages
        ))
        self.assertTrue(all(
            message.motor_cmd[index].q == target[offset]
            for message in hold_messages
            for offset, index in enumerate(ARM_MOTOR_INDICES)
        ))

    def test_rejects_stale_state_before_publishing(self):
        state = available_state()
        state["age_ms"] = 251
        controller, publisher = self.make_controller(state)
        with self.assertRaisesRegex(G1ArmSdkError, "Fresh"):
            controller.move_to([0.0, 0.0, 0.0, 0.87, 0.0, 0.0, 0.0, 0.0, 0.87, 0.0])
        self.assertEqual(publisher.messages, [])

    def test_stop_request_aborts_interpolation(self):
        controller, publisher = self.make_controller()
        checks = iter((False, True))
        with self.assertRaisesRegex(G1ArmSdkError, "stopped by teacher"):
            controller.move_to(
                [0.3, 0.3, 0.3, 1.1, 0.3, 0.3, -0.3, 0.3, 1.1, 0.3],
                lambda: next(checks),
            )
        self.assertGreaterEqual(len(publisher.messages), 1)

    def test_unitree_factory_uses_only_rt_arm_sdk_channel(self):
        created = {}

        class FakeSdkPublisher(FakePublisher):
            def __init__(self, topic, message_type):
                super().__init__()
                created["topic"] = topic
                created["message_type"] = message_type

            def Init(self):
                return 0

        class FakeCrc:
            def Crc(self, message):
                return 1

        package_names = (
            "unitree_sdk2py",
            "unitree_sdk2py.core",
            "unitree_sdk2py.idl",
            "unitree_sdk2py.idl.unitree_hg",
            "unitree_sdk2py.idl.unitree_hg.msg",
            "unitree_sdk2py.utils",
        )
        modules = {}
        for name in package_names:
            module = types.ModuleType(name)
            module.__path__ = []
            modules[name] = module
        channel_module = types.ModuleType("unitree_sdk2py.core.channel")
        channel_module.ChannelPublisher = FakeSdkPublisher
        default_module = types.ModuleType("unitree_sdk2py.idl.default")
        default_module.unitree_hg_msg_dds__LowCmd_ = FakeMessage
        idl_module = types.ModuleType("unitree_sdk2py.idl.unitree_hg.msg.dds_")
        idl_module.LowCmd_ = object
        crc_module = types.ModuleType("unitree_sdk2py.utils.crc")
        crc_module.CRC = FakeCrc
        modules.update({
            channel_module.__name__: channel_module,
            default_module.__name__: default_module,
            idl_module.__name__: idl_module,
            crc_module.__name__: crc_module,
        })
        with patch.dict(sys.modules, modules):
            create_unitree_g1_arm_sdk(lambda: available_state())
        self.assertEqual(created, {"topic": "rt/arm_sdk", "message_type": object})


if __name__ == "__main__":
    unittest.main()
