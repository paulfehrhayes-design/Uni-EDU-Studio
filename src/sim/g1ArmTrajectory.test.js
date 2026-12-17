import assert from 'node:assert/strict';
import test from 'node:test';
import {
  ARM_CONTROL_PERIOD_SECONDS,
  ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
  ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
  ARM_SDK_TARGET_RATE_HZ,
  DEFAULT_ARM_POSE_RAD,
  armTransitionDurationForSpeed,
  armTransitionPeakSpeedForDuration,
  armTransitionSpeedForDuration,
  armMotionPlaybackTransitionSeconds,
  armMotionInterpolationProgress,
  buildArmMotionFrames,
  defaultArmTransitionSeconds,
  createArmMotionWorkspace,
  createRobotTrajectoryTargets,
  getArmMotionFrameAtTime,
  getArmMotionTimeline,
  minimumArmTransitionSeconds,
  normalizeArmMotionWorkspace,
  promoteArmMotionFrame,
  retimeArmTransitionAtConstantSpeed,
  validateArmMotionWorkspace,
} from './g1ArmTrajectory.js';
import { G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND } from './g1ArmJointLimits.js';

function twoPoseWorkspace() {
  const workspace = createArmMotionWorkspace('Two poses');
  const target = [...workspace.keyframes[0].target_rad];
  target[0] = 0.85;
  workspace.keyframes.push({
    id: 'keyframe-2',
    target_rad: target,
    hold_seconds: 2,
  });
  workspace.motion_type = 'gesture';
  workspace.return_transition_seconds = defaultArmTransitionSeconds(
    target,
    DEFAULT_ARM_POSE_RAD,
  );
  workspace.transitions.push({
    id: 'transition-2',
    from_keyframe_id: workspace.keyframes[0].id,
    to_keyframe_id: 'keyframe-2',
    duration_seconds: 1,
  });
  return workspace;
}

test('arm trajectory minimum duration follows the largest joint delta and safe speed', () => {
  const workspace = createArmMotionWorkspace();
  const target = [...workspace.keyframes[0].target_rad];
  target[0] += 0.5;
  assert.equal(ARM_SDK_TARGET_RATE_HZ, 250);
  assert.equal(ARM_MAX_JOINT_SPEED_RAD_PER_SECOND, 30);
  assert.equal(ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND, 3);
  assert.equal(minimumArmTransitionSeconds(workspace.keyframes[0].target_rad, target), 0.5 / 30);
  assert.equal(defaultArmTransitionSeconds(workspace.keyframes[0].target_rad, target), 0.168);
  assert.equal(minimumArmTransitionSeconds(target, target), ARM_CONTROL_PERIOD_SECONDS);
});

test('waist yaw is interpolated, speed-limited, and included in physical trajectory targets', () => {
  assert.equal(G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND, 30);
  const workspace = createArmMotionWorkspace('Waist pose');
  workspace.keyframes[0].waist_yaw_rad = 0.6;
  workspace.transitions[0].duration_seconds = defaultArmTransitionSeconds(
    DEFAULT_ARM_POSE_RAD,
    DEFAULT_ARM_POSE_RAD,
    workspace.trajectory_profile,
    0,
    0.6,
  );
  workspace.return_transition_seconds = defaultArmTransitionSeconds(
    DEFAULT_ARM_POSE_RAD,
    DEFAULT_ARM_POSE_RAD,
    workspace.trajectory_profile,
    0.6,
    0,
  );

  validateArmMotionWorkspace(workspace);
  assert.equal(
    minimumArmTransitionSeconds(
      DEFAULT_ARM_POSE_RAD,
      DEFAULT_ARM_POSE_RAD,
      'smoothstep',
      0,
      0.6,
    ),
    0.6 * 1.5 / G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
  );
  const halfway = getArmMotionFrameAtTime(
    workspace,
    workspace.transitions[0].duration_seconds / 2,
  );
  assert.ok(Math.abs(halfway.waist_yaw_rad - 0.3) < 1e-9);
  const trajectory = createRobotTrajectoryTargets(workspace);
  assert.equal(trajectory.targets[0].waist_yaw_rad, 0.6);
  assert.equal(trajectory.targets.at(-1).waist_yaw_rad, 0);
});

test('legacy arm-only workspaces continue omitting waist commands', () => {
  const workspace = createArmMotionWorkspace('Legacy workspace');
  delete workspace.keyframes[0].waist_yaw_rad;

  const trajectory = createRobotTrajectoryTargets(workspace);
  assert.ok(trajectory.targets.every((target) => !('waist_yaw_rad' in target)));
});

test('transition speed input maps to a duration within the SDK execution limit', () => {
  const workspace = createArmMotionWorkspace();
  const from = workspace.keyframes[0].target_rad;
  const target = [...from];
  target[0] += 0.5;
  const duration = armTransitionDurationForSpeed(from, target, 0.25);
  assert.equal(duration, 2);
  assert.equal(armTransitionSpeedForDuration(from, target, duration), 0.25);
  const maximumSpeedDuration = armTransitionDurationForSpeed(from, target, 30);
  assert.equal(maximumSpeedDuration, 0.02);
  assert.equal(armTransitionSpeedForDuration(from, target, maximumSpeedDuration), 25);
  assert.throws(() => armTransitionDurationForSpeed(from, target, 30.01), /no greater than/);
});

test('changing pose distance adjusts transition duration while preserving peak speed', () => {
  const from = [...DEFAULT_ARM_POSE_RAD];
  const originalTarget = [...from];
  originalTarget[0] += 0.5;
  const nextTarget = [...from];
  nextTarget[0] += 1;
  const shorterTarget = [...from];
  shorterTarget[0] += 0.25;
  const speed = 0.5;
  const originalDuration = armTransitionDurationForSpeed(from, originalTarget, speed);

  const longerDuration = retimeArmTransitionAtConstantSpeed(
    from,
    originalTarget,
    originalDuration,
    from,
    nextTarget,
  );
  const shorterDuration = retimeArmTransitionAtConstantSpeed(
    from,
    originalTarget,
    originalDuration,
    from,
    shorterTarget,
  );

  assert.equal(longerDuration, 2);
  assert.equal(shorterDuration, 0.5);
  assert.equal(armTransitionSpeedForDuration(from, nextTarget, longerDuration), speed);
  assert.equal(armTransitionSpeedForDuration(from, shorterTarget, shorterDuration), speed);

  const tooFastPreviousDuration = retimeArmTransitionAtConstantSpeed(
    from,
    originalTarget,
    ARM_CONTROL_PERIOD_SECONDS / 2,
    from,
    shorterTarget,
  );
  assert.equal(
    tooFastPreviousDuration,
    armTransitionDurationForSpeed(from, shorterTarget, ARM_MAX_JOINT_SPEED_RAD_PER_SECOND),
  );
});

test('new arm workspaces use the default joint speed for pose transitions', () => {
  const target = [...createArmMotionWorkspace().keyframes[0].target_rad];
  target[0] += 0.6;
  const workspace = createArmMotionWorkspace('Default-speed motion', { targets: [target] });
  assert.equal(workspace.trajectory_profile, 'smoothstep');
  assert.equal(workspace.transitions[0].duration_seconds, (0.6 * 1.5) / ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND);
  assert.ok(Math.abs(armTransitionSpeedForDuration(
    DEFAULT_ARM_POSE_RAD,
    target,
    workspace.transitions[0].duration_seconds,
    workspace.trajectory_profile,
  ) - ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND) < 0.001);
  const tinyTarget = [...DEFAULT_ARM_POSE_RAD];
  tinyTarget[0] += 0.01;
  const tinyDuration = armTransitionDurationForSpeed(
    DEFAULT_ARM_POSE_RAD,
    tinyTarget,
    ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    'smoothstep',
  );
  assert.equal(tinyDuration, ARM_CONTROL_PERIOD_SECONDS);
  assert.ok(Math.abs(
    armTransitionPeakSpeedForDuration(
      DEFAULT_ARM_POSE_RAD,
      tinyTarget,
      tinyDuration,
      'smoothstep',
    ) - 2.5) < 1e-12);
});

test('legacy arm playback preserves recorded transition time while new motion uses the selected speed', () => {
  assert.equal(armMotionPlaybackTransitionSeconds(0.1, 0.6, 3, true), 0.1);
  assert.equal(armMotionPlaybackTransitionSeconds(0.03, 0.6), 0.032);
  assert.ok(Math.abs(armMotionPlaybackTransitionSeconds(0.1, 0.6, 3) - 0.3) < 1e-12);
  assert.equal(armMotionPlaybackTransitionSeconds(0.3, 0.6, 30), 0.032);
  assert.equal(
    armMotionPlaybackTransitionSeconds(0.001, 0, 3, true),
    ARM_CONTROL_PERIOD_SECONDS,
  );
});

test('new motions ease in and out while Legacy recordings retain linear interpolation', () => {
  assert.equal(armMotionInterpolationProgress(0.25, 'smoothstep'), 0.15625);
  assert.equal(armMotionInterpolationProgress(0.25, 'recorded_linear'), 0.25);

  const target = [...DEFAULT_ARM_POSE_RAD];
  target[0] += 0.9;
  const workspace = createArmMotionWorkspace('Eased motion', { targets: [target] });
  workspace.keyframes[0].hold_seconds = 0;
  workspace.transitions[0].duration_seconds = 1;
  workspace.return_transition_seconds = 1;
  const easedQuarter = getArmMotionFrameAtTime(workspace, 0.25).joints_rad[0];
  assert.ok(Math.abs(easedQuarter - (DEFAULT_ARM_POSE_RAD[0] + 0.9 * 0.15625)) < 1e-9);

  workspace.trajectory_profile = 'recorded_linear';
  const linearQuarter = getArmMotionFrameAtTime(workspace, 0.25).joints_rad[0];
  assert.equal(linearQuarter, DEFAULT_ARM_POSE_RAD[0] + 0.9 * 0.25);
});

test('arm motion preview interpolates transition and hold samples at the selected density', () => {
  const workspace = twoPoseWorkspace();
  workspace.preview_sample_hz = 5;
  const frames = buildArmMotionFrames(workspace);
  assert.equal(frames[0].time, ARM_CONTROL_PERIOD_SECONDS);
  const expectedDuration = workspace.keyframes.reduce((total, frame, index) => (
    total + workspace.transitions[index].duration_seconds + frame.hold_seconds
  ), 0) + workspace.return_transition_seconds;
  assert.ok(Math.abs(frames.at(-1).time - expectedDuration) < 0.0001);
  assert.equal(frames.at(-1).kind, 'return');
  assert.equal(frames.at(-1).joints_rad[0], DEFAULT_ARM_POSE_RAD[0]);
  assert.ok(frames.some((frame) => frame.kind === 'hold'));
});

test('unsafe Legacy references can be previewed without becoming valid robot trajectories', () => {
  const workspace = createArmMotionWorkspace('Legacy reference');
  workspace.trajectory_profile = 'recorded_linear';
  workspace.keyframes[0].target_rad = [
    -1.36, -1.21, -0.25, 0.96, -1.42,
    0.35, -0.18, 0, 0.87, 0,
  ];
  workspace.transitions[0].duration_seconds = 1;

  assert.throws(() => buildArmMotionFrames(workspace), /self-collision and clearance check/);
  const previewFrames = buildArmMotionFrames(workspace, { allowUnsafePreview: true });
  assert.equal(previewFrames.at(-1).kind, 'return');
  assert.throws(() => createRobotTrajectoryTargets(workspace), /self-collision and clearance check/);
});

test('gesture tests return directly to rest unless a repeat cycle is requested', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].hold_seconds = 3;
  const trajectory = createRobotTrajectoryTargets(workspace);
  assert.equal(trajectory.target_rate_hz, ARM_SDK_TARGET_RATE_HZ);
  assert.equal(trajectory.ending_behavior, 'release_in_final');
  assert.equal(trajectory.targets.length, 3);
  assert.equal(trajectory.targets[1].keyframe_id, 'keyframe-2');
  assert.equal(trajectory.targets[1].hold_seconds, 3);
  assert.equal(trajectory.targets[2].kind, 'return');
  assert.deepEqual(trajectory.targets[2].target_rad, DEFAULT_ARM_POSE_RAD);

  const repeatTest = createRobotTrajectoryTargets(workspace, { includeGestureRepeat: true });
  assert.equal(repeatTest.targets.length, 4);
  assert.equal(repeatTest.targets.at(-2).keyframe_id, workspace.keyframes[0].id);
  assert.equal(repeatTest.targets.at(-2).kind, 'repeat');
  assert.deepEqual(repeatTest.targets.at(-1).target_rad, DEFAULT_ARM_POSE_RAD);
  assert.equal(repeatTest.targets.at(-1).kind, 'return');
});

test('recorded pose-release samples are previewed, tested, and safety-validated in order', () => {
  const workspace = twoPoseWorkspace();
  const released = [...DEFAULT_ARM_POSE_RAD];
  workspace.return_samples = [{
    id: 'release-1',
    target_rad: released,
    transition_seconds: 0.2,
  }];
  workspace.return_transition_seconds = ARM_CONTROL_PERIOD_SECONDS;

  const timeline = getArmMotionTimeline(workspace);
  const releaseStart = timeline.return_transitions[0].start_time_seconds;
  const halfway = getArmMotionFrameAtTime(workspace, releaseStart + 0.1);
  assert.equal(halfway.kind, 'return');
  assert.equal(halfway.transition_id, 'release-1');
  assert.ok(halfway.joints_rad[0] < workspace.keyframes.at(-1).target_rad[0]);

  const frames = buildArmMotionFrames(workspace);
  assert.ok(frames.some((frame) => frame.kind === 'return' && frame.transition_id === 'release-1'));
  const targets = createRobotTrajectoryTargets(workspace).targets;
  assert.equal(targets.at(-2).transition_id, 'release-1');
  assert.deepEqual(targets.at(-2).target_rad, released);
  assert.equal(targets.at(-1).kind, 'return');

  workspace.return_samples[0].transition_seconds = 0.001;
  assert.throws(() => validateArmMotionWorkspace(workspace), /Recorded return sample 1 is too short/);
  workspace.motion_type = 'gesture';
  workspace.keyframes.push({
    id: 'keyframe-3',
    target_rad: [...workspace.keyframes[0].target_rad],
    hold_seconds: 0,
  });
  workspace.transitions.push({
    id: 'transition-3',
    from_keyframe_id: workspace.keyframes[1].id,
    to_keyframe_id: 'keyframe-3',
    duration_seconds: 0,
  });
  workspace.return_samples = Array.from({ length: 128 }, (_, index) => ({
    id: `release-${index}`,
    target_rad: released,
    transition_seconds: 0.1,
  }));
  assert.throws(() => validateArmMotionWorkspace(workspace), /130-target physical test limit/);
});

test('legacy return endings migrate to a final-pose hold and release', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].hold_seconds = 0;
  workspace.ending = { behavior: 'return_to_start', return_seconds: 2.5 };
  const normalized = normalizeArmMotionWorkspace(workspace);
  assert.deepEqual(normalized.ending, { behavior: 'release_in_final' });
  assert.equal(normalized.keyframes.at(-1).hold_seconds, 2.5);
  assert.doesNotThrow(() => validateArmMotionWorkspace(normalized));
});

test('version-one poses migrate their incoming durations into separate transitions', () => {
  const workspace = twoPoseWorkspace();
  workspace.schema_version = 1;
  workspace.keyframes.forEach((frame, index) => {
    frame.transition_seconds = workspace.transitions[index].duration_seconds;
  });
  delete workspace.transitions;
  const normalized = normalizeArmMotionWorkspace(workspace);
  assert.equal(normalized.schema_version, 2);
  assert.equal(normalized.transitions[0].duration_seconds, ARM_CONTROL_PERIOD_SECONDS);
  assert.equal(normalized.transitions[1].duration_seconds, 1);
  assert.ok(normalized.keyframes.every((frame) => !('transition_seconds' in frame)));
  assert.doesNotThrow(() => validateArmMotionWorkspace(normalized));
});

test('normalizing an older version-two workspace gives zero-motion segments an SDK tick', () => {
  const workspace = createArmMotionWorkspace();
  workspace.transitions[0].duration_seconds = 0;
  const normalized = normalizeArmMotionWorkspace(workspace);
  assert.equal(normalized.transitions[0].duration_seconds, ARM_CONTROL_PERIOD_SECONDS);
  assert.doesNotThrow(() => validateArmMotionWorkspace(normalized));
});

test('arm frame promotion creates a keyframe and invalidates prior test approval', () => {
  const workspace = twoPoseWorkspace();
  workspace.lifecycle = { test_status: 'passed', test_evidence: { id: 'test-1' }, approved: true };
  const frame = {
    keyframe_id: 'keyframe-1',
    joints_rad: workspace.keyframes[0].target_rad.map((value, index) => (
      index === 1 ? value + 0.2 : value
    )),
  };
  const next = promoteArmMotionFrame(workspace, frame);
  assert.equal(next.keyframes.length, 3);
  assert.equal(next.lifecycle.test_status, 'untested');
  assert.equal(next.lifecycle.approved, false);
  assert.doesNotThrow(() => validateArmMotionWorkspace(next));
});

test('promoting an in-between splits its transition and preserves the sampled time', () => {
  const workspace = twoPoseWorkspace();
  const sample = buildArmMotionFrames(workspace).find((frame) => (
    frame.kind === 'transition' && frame.transition_id === workspace.transitions[1].id
      && frame.time > 1.2 && frame.time < 1.7
  ));
  assert.ok(sample);
  const next = promoteArmMotionFrame(workspace, sample);
  assert.equal(next.transitions[1].duration_seconds + next.transitions[2].duration_seconds, 1);
  assert.equal(next.keyframes[1].target_rad[0], sample.joints_rad[0]);
  assert.doesNotThrow(() => validateArmMotionWorkspace(next));
});

test('hold scrubbing supports an exact editable time without generating hold-rate samples', () => {
  const workspace = twoPoseWorkspace();
  const before = getArmMotionTimeline(workspace);
  const frames = buildArmMotionFrames(workspace);
  const holdSample = getArmMotionFrameAtTime(workspace, 0.5);
  assert.equal(holdSample.kind, 'hold');
  assert.equal(holdSample.time, 0.5);
  assert.ok(frames.length < 30);

  const promoted = promoteArmMotionFrame(workspace, holdSample);
  assert.equal(getArmMotionTimeline(promoted).duration_seconds, before.duration_seconds);
  assert.doesNotThrow(() => validateArmMotionWorkspace(promoted));
});

test('arm trajectory rejects impossible transition times and out-of-range values', () => {
  const workspace = twoPoseWorkspace();
  workspace.transitions[1].duration_seconds = 0.01;
  assert.throws(() => buildArmMotionFrames(workspace), /too short/);
  workspace.transitions[1].duration_seconds = 1;
  workspace.keyframes[1].target_rad[0] = 4;
  assert.throws(() => validateArmMotionWorkspace(workspace), /invalid joint values/);
});

test('arm trajectory accepts Legacy elbow angles within model limits when collision-free', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].target_rad[3] = -0.9;
  assert.doesNotThrow(() => validateArmMotionWorkspace(workspace));
});

test('arm trajectory rejects safe keyframes whose connecting path collides', () => {
  const first = [
    -0.17891647942317634, 0.7832003372370964, -2.5735696745105088, 1.0595697944315148, 0.47518926996689537,
    -3.059084550838359, -1.0487398433068302, 0.47218023349717253, 1.2725484295984726, 0.21968290555619818,
  ];
  const second = [
    0.23076100851539527, 0.19395108373314152, 0.36345297200605264, 0.6665399100219829, -1.8034540817959437,
    2.616664731465187, 0.08024796119467359, -1.8717916784500703, 0.9219647385308516, 1.0678073388821914,
  ];
  const workspace = createArmMotionWorkspace('Unsafe transition', { targets: [first, second] });

  assert.throws(
    () => validateArmMotionWorkspace(workspace),
    /transition passes through a self-collision/,
  );
});

test('naturalized Ruckig samples drive preview while preserving authored keyframes', () => {
  const target = [...DEFAULT_ARM_POSE_RAD];
  target[0] = 0.5;
  const workspace = createArmMotionWorkspace('Naturalized action', { targets: [target] });
  const incoming = workspace.transitions[0];
  const incomingDuration = incoming.duration_seconds;
  const returnDuration = workspace.return_transition_seconds;
  const withWaist = (positions, waist = 0) => [...positions, waist];
  const midpoint = [...DEFAULT_ARM_POSE_RAD];
  midpoint[0] = (DEFAULT_ARM_POSE_RAD[0] + target[0]) / 2;
  const returnMidpoint = [...DEFAULT_ARM_POSE_RAD];
  returnMidpoint[0] = (target[0] + DEFAULT_ARM_POSE_RAD[0]) / 2;

  workspace.trajectory_profile = 'ruckig';
  workspace.naturalization = {
    engine: 'ruckig',
    original_trajectory_profile: 'smoothstep',
    segments: [
      {
        id: incoming.id,
        duration_seconds: incomingDuration,
        time_seconds: [0, incomingDuration / 2, incomingDuration],
        positions_rad: [
          withWaist(DEFAULT_ARM_POSE_RAD),
          withWaist(midpoint),
          withWaist(target),
        ],
      },
      {
        id: 'return_to_start',
        duration_seconds: returnDuration,
        time_seconds: [0, returnDuration / 2, returnDuration],
        positions_rad: [
          withWaist(target),
          withWaist(returnMidpoint),
          withWaist(DEFAULT_ARM_POSE_RAD),
        ],
      },
    ],
  };

  const halfway = getArmMotionFrameAtTime(workspace, incomingDuration / 2);
  assert.ok(Math.abs(halfway.joints_rad[0] - midpoint[0]) < 1e-9);
  assert.deepEqual(workspace.keyframes[0].target_rad, target);
  assert.ok(buildArmMotionFrames(workspace).some((frame) => (
    frame.kind === 'transition' && Math.abs(frame.joints_rad[0] - midpoint[0]) < 1e-9
  )));
});

test('arm workspaces support more than 32 editable poses up to the configured cap', () => {
  const workspace = createArmMotionWorkspace();
  workspace.motion_type = 'gesture';
  const initialTarget = [...workspace.keyframes[0].target_rad];
  for (let index = 1; index < 128; index += 1) {
    workspace.keyframes.push({
      id: `keyframe-${index + 1}`,
      target_rad: [...initialTarget],
      hold_seconds: 1,
    });
    workspace.transitions.push({
      id: `transition-${index + 1}`,
      from_keyframe_id: workspace.keyframes[index - 1].id,
      to_keyframe_id: `keyframe-${index + 1}`,
      duration_seconds: ARM_CONTROL_PERIOD_SECONDS,
    });
  }
  assert.doesNotThrow(() => validateArmMotionWorkspace(workspace));
  workspace.keyframes.push({
    id: 'keyframe-over-limit',
    target_rad: [...initialTarget],
    hold_seconds: 1,
  });
  workspace.transitions.push({
    id: 'transition-over-limit',
    from_keyframe_id: workspace.keyframes.at(-2).id,
    to_keyframe_id: 'keyframe-over-limit',
    duration_seconds: ARM_CONTROL_PERIOD_SECONDS,
  });
  assert.throws(() => validateArmMotionWorkspace(workspace), /128 keyframes/);
});
