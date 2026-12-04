# Teacher Guide

This is a simple classroom workflow for one robot and many students.

## 1. First-time setup
Before class:
1. Make sure the robot or host computer is connected to the same Wi-Fi as the students.
2. Start the app on the teacher machine or robot host.
3. Open the browser to the host address, for example:
   - `http://<robot-ip>:5179`
   - or `http://localhost:5173` for local development

## 2. Log in as teacher
Use the default teacher login:
- username: `teacher`
- password: `teacher`

This is the main account for classroom management.

## 3. Manage student accounts
Open the teacher **Open queue** panel and use **Manage classroom accounts** to create a student login:
- usernames are 3–32 characters and may contain letters, numbers, `_` or `-`
- initial passwords must be 8–128 characters and cannot be only whitespace
- students may register their own student accounts; public registration cannot create teacher accounts. Teachers can create student or teacher accounts and remove classroom accounts from the Open queue panel.

Use **Delete** beside an account to remove it. The currently signed-in teacher cannot delete their own account, and the last teacher account is protected. A running classroom job or active robot operation associated with the account must finish before deletion. Deletion permanently removes that user's saved programs, projects, submissions, and account-owned navigation/scan records; their login sessions are revoked. The shared classroom map is retained, with its publisher label changed to `deleted account`.

## 4. Check the classroom
The teacher view lets you:
- see student submissions
- inspect the exact queued SDK/DUET code preview and planner mode, waypoint, and map details
- load a submitted program into the teacher IDE or planner grid for review
- create and remove classroom accounts
- delete queue items
- pause or stop the current robot run
- clear the queue

## 5. Review student work
For each student submission:
1. Open **Review exact command preview** and inspect the submitted code and, for planner requests, the mode, waypoints, route variants, and map identity.
2. Use **Load for teacher review** to repopulate the IDE or planner grid. Autonomous requests are only shown on a map with the matching map ID, version, and frame.
3. Look for problems and use the simulator preview when appropriate.
4. Approve physical execution explicitly. The IDE/Blocks run prompt displays the exact program; planner run prompts show the route or initial SDK commands. Students cannot call physical execution endpoints.

## 6. Start the robot queue
When the robot is ready:
- review the exact preview for the next queued request
- click **Run next** and confirm the teacher-approval prompt to authorize that specific displayed program
- watch the simulation first if needed
- run the student code only when safe

## Teacher robot controls

Open the **Robot Controls** sidebar tab while signed in as a teacher. Each button sends one named, bounded action through the selected controller and asks for confirmation before movement. Legacy controls include Stand/Ready, squat-to-stand, lie-to-stand, stand-to-squat, one-step directions, 45-degree turns, and common arm actions. DUET adds short, conservative direction controls and its approved arm poses/gestures. **Stop robot motion** remains available during a run. Legacy stop requests locomotion stop and interrupts cooperative low-level arm sequences; it cannot cancel an accepted high-level arm preset or FSM/mode transition. DUET stop requests zero velocity and ends the controller's active arm leases. Neither stop verifies physical immobility; use the independent emergency stop if movement continues.

With **Legacy SDK** selected, the mode buttons send short wireless-controller input pulses using the handheld mappings: **L2+Y** (Zero movement), **L2+B** (Damping), **L2+Up** (Locked standing), and **R2+A** (Running). These request the mapped input; the app does not verify the resulting mode. Confirm the robot state onsite before continuing, and do not retry an uncertain transition.

DUET's teacher FSM buttons mirror the deployed handheld map: **L1+Up (F1) → FixStand**, **R2+X (F2) → Velocity**, and **L1+A → damped Passive**. The app reads the controller's current FSM and enables only transitions configured from that state. It refuses to guess when the state is unknown, waits for FixStand's configured three-second interpolation before enabling Velocity, and requires the separate DUET hardware-acceptance gate before active FixStand/Velocity transitions. Each transition also requires an onsite stability/clear-area/emergency-stop confirmation. FixStand from Velocity is only the supervised harness-hold action; use it only after confirming the robot is upright and stable. The app reports FSM changes, not physical posture attainment.

DUET FSM controls require rebuilding and restarting the deployed controller so its gateway can report the active FSM and accept state-graph-checked teacher requests from Handoff onward. If the panel reports the feature unavailable or a transition is not confirmed, inspect the controller build/status and use the physical handheld only after a qualified onsite operator verifies the actual state. Do not retry an uncertain transition blindly. The controls deliberately do not combine FixStand and Velocity into an automatic multi-state macro: the teacher must verify the intermediate state and allow the posture interpolation to finish.

## Legacy visual arm motion planner

In **Settings → Legacy Arm SDK target tester**, open **Visual arm motion planner** and choose **Create Pose** or **Create Gesture**. A pose has one target; its incoming and return-to-relaxed-default transitions each have editable duration and peak speed. A gesture has multiple keyframes with the same per-transition controls. The timeline shows the pose/gesture hold intervals. The physical gesture test also includes its last-to-first repeat transition and the final return to relaxed default; gesture repeat blocks stay unavailable until that complete path has been tested and approved. New transitions default to 3 rad/s and peak-speed fields are capped at 30 rad/s, matching the G1-23 arm velocity limiter used by [Unitree's XR teleoperation controller](https://github.com/unitreerobotics/xr_teleoperate/blob/main/teleop/robot_control/robot_arm.py). Robot targets are sent at 250 Hz. These are command settings, not a guarantee that the hardware can safely attain every configured speed; supervise physical tests and retain the robot's stop procedure. Existing saved transition durations are preserved. The editor clamps joint values to the G1 model limits. Scrub or play the interpolated preview, and promote an in-between sample to an editable keyframe; the transition is split around the new keyframe while preserving the sample's timing when possible. Switching a multi-keyframe gesture to Pose asks before keeping only the selected frame. Older saved workspaces are upgraded to the separate-transition format when opened and must be retested before the new pose/gesture commands are available.

Workspaces, editor position, approval state, and publication state are saved per teacher. A physical test stores the complete bounded capture on the server: requested/catalog targets and timing, timestamps, distinct measured joint and LowState samples, pose/joint snapshots, per-target P95 errors, and telemetry quality. Teachers can download the evidence from the planner. Workspace exports carry a server-authenticated token so approval can only be restored by an unchanged export from the same server and teacher; unsigned imports return to an untested draft. Raw test evidence is a separate download and is not included in workspace exports. Editing a tested or approved trajectory invalidates its test/approval and removes its published student command. A physical test requires the teacher to confirm that the robot is upright and stationary and the arm area is clear. Test the full sequence only under direct supervision; the bridge also requires fresh low-level telemetry and releases SDK arm control at completion or stop. Approval is a separate teacher action after a passing measured tracking result and direct teacher observation.

Only a physically tested and teacher-approved motion can be published to student Blocks/IDE. Published poses appear under **Poses** with a configurable hold (default 1 second); gestures appear under **Gestures** with a configurable speed capped at 30 rad/s. A **Saved arm motions** block is also available for directly playing a published trajectory. **Run gesture** plays a configurable number of full cycles (default 1, up to 20). Counts above one are available only after the repeating cycle has been physically tested and approved, including the last-to-first transition. Older `robot.gesture(motion_id, speed)` scripts remain valid and run one cycle; new scripts include the cycle count. After the requested cycles, the arm returns to relaxed default. The timed gesture blocks repeat the gesture until their duration: one stops at the threshold and returns to relaxed default, while the other finishes its current cycle before returning. Inside `robot.concurrent()`, the two **with other action** gesture blocks repeat alongside the peer action; one stops when that action ends, and the other finishes its current cycle first. Both return to relaxed default. A pose can also be held while the other branch of a concurrent block runs. Poses and gestures return to the relaxed default and release arm SDK control. `robot.shared_motion(...)` and `robot.arm_motion(...)` remain supported for older programs. The new typed pose/gesture commands require a workspace retested with its return transition included. Classroom execution still follows the teacher-reviewed run workflow. The app has not verified compatibility with the specific G1 EDU firmware/controller configuration or any real robot movement; validate the exact hardware, SDK channel ownership, clear area, and emergency-stop procedure with a qualified onsite operator before use.

## DUET v2 supervised commissioning

DUET v2 commissioning is a separate teacher-only workflow and never uses the legacy SDK executor. Do not run it unless a qualified operator has prepared the exact G1 EDU 23-DOF robot, the deployed policy, a clear work area, and a reachable emergency stop. Hardware acceptance has not been performed by this workspace.

On the robot host, build the modified DUET controller. Teacher-confirmed **Connect** may start it in a no-command Handoff state when no Legacy SDK program is active. An idle SDK client may remain initialized, but legacy motion commands are blocked while the DUET service is active. If DUET is already in Velocity, **Connect** acquires the app lease without changing the FSM. Connect does not otherwise change the FSM or implement a physical ownership handoff. If the robot is already in Velocity, leave it there; do not send it through FixStand. The gateway-unavailable status does not establish the robot's actual FSM or posture. A qualified onsite operator must verify the controller and robot state and use the configured FixStand → Velocity controls only if that verified state and the model-specific procedure require the transition. If the state cannot be verified, do not guess or issue a mode transition. For the backend commissioning controls, set `DUET_PHYSICAL_ENABLED=true`, `DUET_COMMISSIONING_ENABLED=true`, the matching private `DUET_CONTROL_DIR`, the exact policy hash in `DUET_EXPECTED_POLICY_ID`, and the configured robot label in `DUET_ROBOT_ID`. The controller requires `DUET_GATEWAY_ENABLED=true`. Do not set `DUET_HARDWARE_ACCEPTANCE_ID` as part of commissioning.

In the DUET V2 connection panel, use **Start full test sequence**. Review the expected result before each bounded step, including the `duet.stop()` program command and the separate direct controller STOP/reset test. You may use **Run again** while a result is awaiting review; this creates another logged attempt without discarding the prior attempt. Record what actually occurred, then select **Next** only when the physical result and measured feedback are acceptable. Fail or abort immediately on unexpected behavior. At the end, use **Copy evidence** to preserve the full report and append-only event log.

A passed software commissioning report is not supervised hardware acceptance and does not unlock normal DUET runs. Only after a qualified operator separately records acceptance on the exact G1 and deployed policy may `DUET_HARDWARE_ACCEPTANCE_ID` be configured to the report ID. Keep physical motion disabled if any acceptance item is outstanding. A STOP acknowledgement does not prove physical immobility.

To switch from DUET to the legacy SDK, stop any running DUET program and wait for its stop confirmation. A qualified onsite operator must then verify the G1 is stable and press **L1+A** to put DUET in its damped Passive state; this is not a zero-torque command, and the app cannot verify physical stability or Passive. In **Settings → Controller application**, select **Legacy SDK** and confirm the handoff. The backend stops the installed `duet-g1-controller.service` and switches only after it reports the service inactive and DUET ownership released. If either check is uncertain, the switch is blocked. DUET **Disconnect** only releases the app lease and is not a controller handoff. After the switch, connect the legacy SDK and explicitly approve any physical run. This in-app stop applies only to the managed service; alternate/manual DUET launchers require onsite resolution.

## Record movement and position for calibration

Teachers can open **Settings → Record movement for calibration** with either controller selected. Enter a name and a sequential command program, confirm the travel area is clear, keep the emergency stop accessible, and select **Run & capture position**. The recorder runs the approved program while sampling fresh Humble ROS base pose and all 23 G1 joint positions from `/joint_states`; this full-body telemetry is used for both DUET and Legacy SDK. DUET's separate ten-joint status feedback is not used as a substitute for the full-body sample.

The capture accepts bounded sequential commands and loops (up to 20 expanded commands and an estimated five minutes), limited to conservative walking/turns, approved arm motions, waits, and resets. Conditions, concurrent command blocks, fast walking, and other robot commands are rejected. DUET locomotion requires its advertised base-velocity capability. Confirm that the area is clear and supervise each physical run; these limits are not a safety certification.

Sampling requests run every 10 ms (up to 100 Hz), subject to ROS/controller updates and API latency. Other app robot-run controls are locked while this capture is active. The recorder requests a controller stop if sampling fails or the five-minute/30,001-sample safeguard is reached. **Stop robot** is also available during a run. Legacy stop requests locomotion stop and interrupts cooperative low-level arm sequences, but cannot cancel an accepted high-level arm preset or FSM/mode transition; a stop acknowledgement does not prove physical immobility. Missing or stale pose or joint feedback discards the capture rather than saving incomplete calibration data.

The provider prefers a fresh `odom` → configured G1 base-frame transform and uses another available configured frame (normally `map`) only when odometry is unavailable. Each sample exports `x/y/z` in meters, yaw in radians, source/base frames, ROS timestamp, freshness, all named joint positions in radians, and capture-relative time. A fresh odometry/localization transform must already be published into the Humble ROS graph; joint angles alone cannot measure base travel.

Recordings can be previewed on the 23-DOF simulator, exported individually or as a collection, and deleted from this same panel. Position previews animate measured base travel/heading and joints; older arm-only recordings remain available and previewable. Exports do not themselves alter the simulator's built-in motions or automatically apply calibration. Keep the TF frame and timestamps when comparing runs; map-frame corrections can shift positions, while odometry may drift over longer runs.

## DUET prompt and vision motion

When DUET v2 is selected, **Prompt to Motion** and **Vision to Motion** both offer two modes:

- **DUET library** compiles prompts or observed poses into approved DUET commands and presets only. Unsupported requests are reported instead of being translated into arbitrary joint targets.
- **Follow and save** creates a bounded command series. Vision currently maps visible arm poses and waves to approved arm commands; it does not infer base movement or reproduce human joint angles. Vision retargeting is approximate.

Vision processing runs in the browser. The MediaPipe Tasks Vision runtime is licensed under Apache-2.0 and is fetched from jsDelivr; the Pose Landmarker Lite model is fetched from Google's MediaPipe model storage. The browser needs network access to those asset hosts. Camera and uploaded-video frames are not sent to Uni-EDU-Studio or saved by this feature.

Review the generated program before running it. Teacher-submitted classroom requests use the regular review queue; only a successfully completed DUET run enables the option to confirm physical review and save a reusable teacher-owned command. The backend validates saved command code, and saved commands appear as a single `duet.saved_motion(...)` call in Blockly and the IDE. Saving does not bypass teacher authorization, controller readiness, hardware acceptance, or the DUET gateway.

## 7. Keep the robot safe
Use these classroom rules:
- only one robot run at a time
- keep the robot area clear
- test commands in simulation before live run
- use simple commands for younger students
- stop immediately if the robot does not behave normally

## 8. Best practice for beginner classes
Good beginner commands:
- Walk Forward
- Walk Backward
- Turn Left
- Turn Right
- Wait
- Stop
- Raise Both Arms

Use simple challenge tasks such as:
- walk to a target
- turn and walk around an obstacle
- follow a path with only a few commands

## 9. Student workflow summary
Students:
- log in
- use an account created by the teacher
- build code in Blocks or IDE
- preview the program
- submit to the queue
- wait for teacher approval

Students can also send Normal path, Sensor-corrected path, or Autonomous
obstacle-aware path requests. These include the generated command preview and
the route details needed for a teacher to load the request into their own
planner workspace. Loading a request does not execute it; a teacher must
review and explicitly approve any physical run.

Teacher:
- review queue
- start approved work
- stop or pause when needed
- keep the class organized

This keeps the robot safe and still allows multiple students to work from different devices.
