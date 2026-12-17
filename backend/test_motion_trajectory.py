import os
from pathlib import Path
import unittest
from unittest.mock import patch

try:
    from .motion_processing.trajectory import (
        MotionTrajectoryError,
        generate_arm_trajectory,
    )
except ImportError:
    from motion_processing.trajectory import (
        MotionTrajectoryError,
        generate_arm_trajectory,
    )


class RuckigTrajectoryTests(unittest.TestCase):
    def test_type_annotations_are_deferred_for_python_38_compatibility(self):
        self.assertIsInstance(
            generate_arm_trajectory.__annotations__["start_positions_rad"],
            str,
        )

    def test_rejects_mismatched_joint_positions(self):
        with self.assertRaisesRegex(MotionTrajectoryError, "counts must match"):
            generate_arm_trajectory([0.0], [0.0, 1.0])

    def test_rejects_speed_above_the_existing_software_ceiling(self):
        with self.assertRaisesRegex(MotionTrajectoryError, "at most 30"):
            generate_arm_trajectory([0.0], [1.0], max_velocity_rad_s=31.0)

    def test_reports_missing_native_worker_instead_of_falling_back(self):
        with patch.dict(os.environ, {"UNI_EDU_RUCKIG_WORKER": "/path/that/does/not/exist"}):
            with self.assertRaisesRegex(MotionTrajectoryError, "worker is not installed"):
                generate_arm_trajectory([0.0], [1.0])

    @unittest.skipUnless(
        os.environ.get("UNI_EDU_RUCKIG_WORKER")
        and Path(os.environ["UNI_EDU_RUCKIG_WORKER"]).is_file(),
        "Build the native Ruckig worker and set UNI_EDU_RUCKIG_WORKER to run this test.",
    )
    def test_synchronized_samples_reach_targets_within_configured_limits(self):
        trajectory = generate_arm_trajectory(
            [0.0] * 11,
            [0.6, -0.3, 0.2, 0.0, 0.1, -0.6, 0.3, -0.2, 0.0, -0.1, 0.25],
            max_velocity_rad_s=2.0,
            max_acceleration_rad_s2=4.0,
            max_jerk_rad_s3=12.0,
            minimum_duration_seconds=1.5,
            sample_period_seconds=0.02,
        )

        self.assertGreaterEqual(trajectory["duration_seconds"], 1.5)
        self.assertEqual(len(trajectory["time_seconds"]), len(trajectory["positions_rad"]))
        self.assertEqual(len(trajectory["positions_rad"][-1]), 11)
        for actual, expected in zip(
            trajectory["positions_rad"][-1],
            [0.6, -0.3, 0.2, 0.0, 0.1, -0.6, 0.3, -0.2, 0.0, -0.1, 0.25],
        ):
            self.assertAlmostEqual(actual, expected, places=7)
        self.assertLessEqual(max(trajectory["peak_velocity_rad_s"]), 2.01)
        self.assertLessEqual(max(trajectory["peak_acceleration_rad_s2"]), 4.05)
        self.assertLessEqual(max(trajectory["peak_jerk_rad_s3"]), 12.5)
        self.assertTrue(all(
            later > earlier
            for earlier, later in zip(trajectory["time_seconds"], trajectory["time_seconds"][1:])
        ))


if __name__ == "__main__":
    unittest.main()
