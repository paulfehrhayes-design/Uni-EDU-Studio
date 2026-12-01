import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import duet_setup
from backend import duet_robot
import yaml


class DuetSetupTests(unittest.TestCase):
    def make_controller(self, root: Path) -> Path:
        controller = root / "vendor" / "DUET" / "deploy" / "robots" / "g1_23dof"
        controller.mkdir(parents=True)
        (controller / "CMakeLists.txt").write_text("project(test)\n", encoding="utf-8")
        (controller / "config").mkdir()
        (controller / "config" / "config.yaml").write_text(
            "FSM:\n  Velocity:\n    policy_dir: config/policy/velocity\n",
            encoding="utf-8",
        )
        return controller

    def test_handheld_fsm_map_and_standing_height_stay_inside_deployed_policy(self):
        project = Path(__file__).resolve().parents[1]
        controller = project / "vendor" / "DUET" / "deploy" / "robots" / "g1_23dof"
        fsm_config = (controller / "config" / "config.yaml").read_text(encoding="utf-8")

        self.assertIn(
            'FixStand: "(LB + up.on_pressed) | F1.on_pressed"',
            fsm_config,
        )
        self.assertIn(
            'Velocity: "(RT + X.on_pressed) | F2.on_pressed"',
            fsm_config,
        )
        self.assertIn(
            'Passive: "LB + A.on_pressed"',
            fsm_config,
        )
        self.assertNotIn("start.on_pressed", fsm_config)

        deploy_include = project / "vendor" / "DUET" / "deploy" / "include"
        height_observation = (
            deploy_include / "isaaclab" / "envs" / "mdp" / "observations" / "observations.h"
        ).read_text(encoding="utf-8")
        self.assertIn("joystick->Y.pressed", height_observation)
        self.assertIn("joystick->X.pressed", height_observation)
        self.assertIn("target = std::clamp(target, lo, hi)", height_observation)
        self.assertNotIn("joystick->up.pressed", height_observation)
        self.assertNotIn("joystick->down.pressed", height_observation)
        self.assertIn("if (!joystick->LB.pressed && joystick->X.pressed)", height_observation)

        rl_state = (controller / "src" / "State_RLBase.cpp").read_text(encoding="utf-8")
        self.assertNotIn("js->Y.pressed", rl_state)
        self.assertNotIn("js->B.pressed", rl_state)
        rl_header = (deploy_include / "FSM" / "State_RLBase.h").read_text(encoding="utf-8")
        self.assertNotIn("ArmPose", rl_header)

        deploy_config = (
            controller / "config" / "policy" / "velocity" / "v0" / "params" / "deploy.yaml"
        ).read_text(encoding="utf-8")
        trained_contract = json.loads(
            (project / "vendor" / "DUET" / "exported" / "deploy_contract.json").read_text(
                encoding="utf-8"
            )
        )
        height_range = re.search(r"(?m)^\s+range:\s*\[([0-9.]+),\s*([0-9.]+)\]", deploy_config)
        standstill = re.search(r"(?m)^\s+standstill:\s*([0-9.]+)", deploy_config)
        self.assertIsNotNone(height_range)
        self.assertIsNotNone(standstill)
        deployed_min, deployed_max = map(float, height_range.groups())
        standstill_height = float(standstill.group(1))
        trained_min, trained_max = map(float, trained_contract["height_command_range"])
        self.assertLessEqual(deployed_min, deployed_max)
        self.assertGreaterEqual(deployed_min, trained_min)
        self.assertLessEqual(deployed_max, trained_max)
        self.assertEqual(standstill_height, deployed_max)

    def test_teacher_fsm_transition_graph_matches_deployed_handheld_config(self):
        project = Path(__file__).resolve().parents[1]
        config = yaml.safe_load(
            (
                project / "vendor" / "DUET" / "deploy" / "robots" / "g1_23dof"
                / "config" / "config.yaml"
            ).read_text(encoding="utf-8")
        )["FSM"]
        state_ids = {
            name.lower(): definition["id"]
            for name, definition in config["_"].items()
        }
        configured_sources = {
            target.lower(): set()
            for target in duet_robot.DUET_FSM_TRANSITIONS
        }
        for source_name, definition in config.items():
            if source_name == "_":
                continue
            for target_name in definition.get("transitions", {}):
                target = target_name.lower()
                if target in configured_sources:
                    configured_sources[target].add(state_ids[source_name.lower()])

        self.assertEqual(configured_sources, duet_robot.DUET_FSM_TRANSITIONS)

    def test_policy_identity_matches_latest_policy_selected_by_controller_config(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            controller = self.make_controller(root)
            for version, contents in (("v0", b"old policy"), ("v2", b"loaded policy")):
                policy = (
                    controller / "config" / "policy" / "velocity"
                    / version / "exported" / "policy.onnx"
                )
                policy.parent.mkdir(parents=True)
                policy.write_bytes(contents)

            expected_policy = (
                controller / "config" / "policy" / "velocity"
                / "v2" / "exported" / "policy.onnx"
            )
            expected = "sha256:" + hashlib.sha256(b"loaded policy").hexdigest()

            self.assertEqual(duet_setup.resolve_loaded_policy(controller), expected_policy.resolve())
            self.assertEqual(duet_setup.policy_identity(controller), expected)

    def test_missing_policy_fails_instead_of_generating_an_unverified_identity(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            controller = self.make_controller(Path(temporary_directory))
            with self.assertRaisesRegex(ValueError, "No exported policy directory"):
                duet_setup.policy_identity(controller)

    def test_preparation_rebuilds_an_existing_executable_incrementally(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            controller = self.make_controller(root)
            (controller.parent.parent / "thirdparty" / "onnxruntime-linux-x64-1.22.0"
             / "lib").mkdir(parents=True)
            (controller.parent.parent / "thirdparty" / "onnxruntime-linux-x64-1.22.0"
             / "lib" / "libonnxruntime.so.1.22.0").touch()
            binary = controller / "build" / "g1_ctrl"
            binary.parent.mkdir()
            binary.write_text("already built", encoding="utf-8")
            binary.chmod(0o755)
            with patch.object(duet_setup.platform, "machine", return_value="x86_64"), \
                    patch.object(duet_setup, "_missing_apt_packages", return_value=[]), \
                    patch.object(duet_setup.subprocess, "run") as run:
                self.assertEqual(duet_setup.prepare_controller(root), str(binary))

        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0][0], "cmake")
        self.assertIn("--build", run.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()
