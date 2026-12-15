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
- inspect the exact queued SDK code preview and planner mode, waypoint, and map details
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

Open the **Robot Controls** sidebar tab while signed in as a teacher. Each button sends one named, bounded Legacy SDK action and asks for confirmation before movement. Controls include Stand/Ready, squat-to-stand, lie-to-stand, stand-to-squat, one-step directions, 45-degree turns, and common arm actions. **Stop robot motion** remains available during a run. Legacy stop requests locomotion stop and interrupts cooperative low-level arm sequences; it cannot cancel an accepted high-level arm preset or FSM/mode transition. Stop acknowledgement does not verify physical immobility; use the independent emergency stop if movement continues.

With **Legacy SDK** selected, the mode buttons send short wireless-controller input pulses using the handheld mappings: **L2+Y** (Zero movement), **L2+B** (Damping), **L2+Up** (Locked standing), and **R2+A** (Running). These request the mapped input; the app does not verify the resulting mode. Confirm the robot state onsite before continuing, and do not retry an uncertain transition.

## Legacy visual arm motion planner

In **Settings → Legacy Arm SDK target tester**, open **Visual arm motion planner** and choose **Create Pose** or **Create Gesture**. A pose has one target; its incoming and return-to-relaxed-default transitions each have editable duration and peak speed. Recorded pose references also show their manually mapped release samples and timing, followed by an editable final alignment to the relaxed default. A gesture has multiple keyframes with the same per-transition controls. Newly authored trajectories use smoothstep acceleration/deceleration; Legacy-recorded trajectories retain linear interpolation and source sample intervals. Physical execution uses a 250 Hz control loop, so requested intervals are rounded up to its 4 ms tick. During a recorded-profile physical test, tracking is sampled while the arm moves instead of inserting the normal post-keyframe settling hold; any explicit hold intervals remain. The timeline shows the pose/gesture hold intervals. The normal gesture test returns to relaxed default; an optional repeat-cycle test also includes the last-to-first transition. Gesture repeat blocks stay unavailable until that complete repeat path has been tested and approved. New transitions default to 3 rad/s and peak-speed fields are capped at 30 rad/s, matching the G1-23 arm velocity limiter used by [Unitree's XR teleoperation controller](https://github.com/unitreerobotics/xr_teleoperate/blob/main/teleop/robot_control/robot_arm.py). Waist yaw has a separate 30 rad/s command cap, below the bundled G1 URDF's 32 rad/s joint velocity limit; planner timing, server validation, and SDK interpolation enforce the cap, including smoothstep peak speed. These are trajectory-command limits, not guarantees of actual hardware speed or safety; supervise physical tests and retain the robot's stop procedure. Existing saved transition durations are preserved. The editor clamps joint values to the G1 model limits. Scrub or play the interpolated preview, and promote an in-between sample to an editable keyframe; the transition is split around the new keyframe while preserving the sample's timing when possible. Switching a multi-keyframe gesture to Pose asks before keeping only the selected frame. Older saved workspaces are upgraded to the separate-transition format when opened and must be retested before the new pose/gesture commands are available.

The teacher-only **Live arm demo** is a transient pose-sequence editor. Delete pose removes the selected frame (at least one pose remains). Its optional clearance-boundary override allows local editing and preview only; the UI names affected pose/transition frames, modeled body parts, and joints. Robot execution stays blocked whenever the override is enabled or the motion fails validation, and the backend independently validates the motion before running it.

The **Action library** includes 13 manually mapped Legacy action commands from `g1-recorded-motions.json`, plus a left-right-flipped version of each. The seven captures paired with `release arm` are mapped as poses; the other six are gestures. Pose mappings retain their selected pose frame, measured hold, recorded release waypoints and intervals, then a short final alignment. Gesture recordings were manually reviewed and end at their first settled relaxed frame; captured idle tails are excluded while active samples and source intervals are retained. The X-ray capture contains a 5.175-second recording gap, so its hold and release timing are manually estimated across that unobserved interval. Choose a built-in action to open an unsaved draft, edit its name or targets, and use **Save draft** to add a safety-valid version to your saved drafts. Unsafe references can be previewed and edited, but joint-limit and model-based self-collision checks disable saving and physical testing until the entire motion passes. The supplied mapping currently has 24 variants that pass these software checks; the X-ray pose and its flipped version remain flagged at affected keyframes. The timeline warnings identify affected frames and joints. Model-derived capsules cover the proximal upper arms, arms, and hands, checking against the G1 torso, head, pelvis, hips, thighs, shins, and feet, as well as collisions between the arms and hands. Leg geometry assumes zero leg-joint angles, so it is not posture-aware or a hardware-safety guarantee. The extra elbow-angle gate has been removed.

Saved drafts, editor position, approval state, and publication state are kept per teacher. Select a saved draft in the **Action library** to open it; save changes explicitly with **Save draft**. Use **Delete action** to remove a saved action; if it is published, its student action is removed too. **Backup this draft** and **Restore backup** are for file transfer, not for opening library actions. A physical test stores the complete bounded capture on the server: requested/catalog targets and timing, timestamps, distinct measured joint and LowState samples, pose/joint snapshots, per-target P95 errors, and telemetry quality. Teachers can download the evidence from the planner. Workspace backups carry a server-authenticated token so approval can only be restored by an unchanged backup from the same server and teacher; unsigned imports return to an untested draft. Raw test evidence is a separate download and is not included in workspace backups. Editing a tested or approved trajectory invalidates its test/approval and removes its published student command. A physical test requires the teacher to confirm that the robot is upright and stationary and the arm area is clear. Test the full sequence only under direct supervision; the bridge also requires fresh low-level telemetry and releases SDK arm control at completion or stop. Approval is a separate teacher action after either a passing tracking result or explicit acceptance of the summarized sensor differences, and direct teacher observation.

Only a physically tested and teacher-approved motion can be published to student Blocks/IDE. Published poses appear under **Poses** with a configurable hold (default 1 second); gestures appear under **Gestures** with a configurable speed capped at 30 rad/s. A **Saved arm motions** block is also available for directly playing a published trajectory. **Run gesture** plays a configurable number of full cycles (default 1, up to 20). Counts above one are available only after the repeating cycle has been physically tested and approved, including the last-to-first transition. Older `robot.gesture(motion_id, speed)` scripts remain valid and run one cycle; new scripts include the cycle count. After the requested cycles, the arm returns to relaxed default. The timed gesture blocks repeat the gesture until their duration: one stops at the threshold and returns to relaxed default, while the other finishes its current cycle before returning. Inside `robot.concurrent()`, the two **with other action** gesture blocks repeat alongside the peer sequence; one stops when that sequence ends, and the other finishes its current cycle first. Both return to relaxed default. Each concurrent block has two sequence slots: commands in each slot run in order, while both slots run at the same time and join before the next block. A pose can also be held while the other sequence runs. Poses and gestures return to the relaxed default and release arm SDK control. `robot.shared_motion(...)` and `robot.arm_motion(...)` remain supported for older programs. The new typed pose/gesture commands require a workspace retested with its return transition included. Classroom execution still follows the teacher-reviewed run workflow. The app has not verified compatibility with the specific G1 EDU firmware/controller configuration or any real robot movement; validate the exact hardware, SDK channel ownership, clear area, and emergency-stop procedure with a qualified onsite operator before use.

## Record movement and position for calibration

Teachers can open **Settings → Record movement for calibration** with **Legacy SDK** selected. Enter a name and a sequential command program, confirm the travel area is clear, keep the emergency stop accessible, and select **Run & capture position**. The recorder runs the approved program while sampling fresh Humble ROS base pose and all 23 G1 joint positions from `/joint_states`.

The capture accepts bounded sequential commands and loops (up to 20 expanded commands and an estimated five minutes), limited to conservative walking/turns, approved arm motions, waits, and resets. Conditions, concurrent command blocks, fast walking, and other robot commands are rejected. Confirm that the area is clear and supervise each physical run; these limits are not a safety certification.

Sampling requests run every 10 ms (up to 100 Hz), subject to ROS/controller updates and API latency. Other app robot-run controls are locked while this capture is active. The recorder requests a controller stop if sampling fails or the five-minute/30,001-sample safeguard is reached. **Stop robot** is also available during a run. Legacy stop requests locomotion stop and interrupts cooperative low-level arm sequences, but cannot cancel an accepted high-level arm preset or FSM/mode transition; a stop acknowledgement does not prove physical immobility. Missing or stale pose or joint feedback discards the capture rather than saving incomplete calibration data.

The provider prefers a fresh `odom` → configured G1 base-frame transform and uses another available configured frame (normally `map`) only when odometry is unavailable. Each sample exports `x/y/z` in meters, yaw in radians, source/base frames, ROS timestamp, freshness, all named joint positions in radians, and capture-relative time. A fresh odometry/localization transform must already be published into the Humble ROS graph; joint angles alone cannot measure base travel.

Recordings can be previewed on the 23-DOF simulator, exported individually or as a collection, and deleted from this same panel. Position previews animate measured base travel/heading and joints; older arm-only recordings remain available and previewable. Exports do not themselves alter the simulator's built-in motions or automatically apply calibration. Keep the TF frame and timestamps when comparing runs; map-frame corrections can shift positions, while odometry may drift over longer runs.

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
