# Custom Arm Motion processing status

The Custom Arm Motion Creator exposes naturalization, constrained text-to-pose entry, and local video capture/file preview under **Advanced settings**. None of these actions starts robot movement. Physical execution continues through the existing teacher approval and G1 controller flow.

## Ruckig naturalization

The normal G1 installer builds the vendored Ruckig 0.19.6 C++ state-to-state worker into the application-managed data directory. It does not install a Python package, use Ruckig's cloud waypoint client, or change the existing SDK virtual environment. The worker is launched by the existing backend and receives finite joint targets and motion limits over standard input.

Naturalization uses synchronized 11-DOF trajectories (10 arm joints plus waist yaw), keeps authored keyframes intact, retains original transition timing for **Restore original**, and increases requested transition durations when Ruckig reports that the requested timing is infeasible. It returns preview samples and validates the generated path against the existing joint limits, velocity/acceleration/jerk limits, and clearance checks. Robot execution regenerates the trajectory from measured state at the 250 Hz SDK period and validates the full path before sending any command.

The software speed ceiling remains 30 rad/s and the naturalization default is 3 rad/s. Acceleration and jerk defaults are 6 rad/s² and 20 rad/s³; these are software configuration values, not verified G1 hardware limits. Existing hardware limits and teacher controls remain authoritative.

The Codespaces build and tests verify the C++ worker with GCC 13 and exercise the simulation/controller integration. They do **not** verify compilation or motion on the Orin NX, the G1's compiler, the physical robot, or the user's exact JetPack image. If the worker is absent or fails, naturalization reports an error and does not fall back to a fake or differently shaped trajectory.

## Prompt-created poses

The prompt tool uses a deterministic grammar, not a generative model. It accepts explicit assignments such as `left elbow to 45 degrees and waist yaw to 10 degrees`, retains unmentioned joints from the preceding pose, and creates a normal editable keyframe. Invalid joint ranges, unsupported prose, collisions, and clearance violations are rejected before the pose is added.

## Video recording and inference

The browser can record a camera clip or preview a selected video file locally. These clips are not uploaded or sent to an external machine. **Video-to-motion conversion is disabled** until an onboard-compatible inference runtime is validated on the G1. The currently audited GEM-X/PyTorch requirements and the upstream SOMA Retargeter platform requirements do not establish compatibility with the stated JetPack 5.1.1/CUDA 11.4 environment. The UI shows this limitation and does not create simulated or placeholder motion.

The selected GEM-X weights and their checksums are recorded in [model_manifest.json](../backend/motion_assets/model_manifest.json), but automatic downloads are disabled. The person detector checksum, SOMA asset terms, G1 runtime compatibility, and inference self-test remain unresolved. See [onboard_motion_compatibility.md](./onboard_motion_compatibility.md).

## Build and test locally

```bash
cmake -S backend/motion_processing -B /tmp/uni-edu-ruckig-build -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/uni-edu-ruckig-build --target arm_motion_ruckig -j2
UNI_EDU_RUCKIG_WORKER=/tmp/uni-edu-ruckig-build/arm_motion_ruckig \
  python3 -m unittest backend.test_motion_trajectory
node --test src/sim/g1ArmTrajectory.test.js src/sim/textToArmMotion.test.js
```

The G1 installer attempts the native build and reports a warning while leaving naturalization unavailable if its build toolchain or disk/RAM preflight is insufficient.
