import assert from 'node:assert/strict';
import test from 'node:test';
import {
  ARM_CONTROL_PERIOD_SECONDS,
  ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
  ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
  ARM_SDK_TARGET_RATE_HZ,
  DEFAULT_ARM_POSE_RAD,
  armTransitionDurationForSpeed,
  armTransitionSpeedForDuration,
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
  assert.equal(defaultArmTransitionSeconds(workspace.keyframes[0].target_rad, target), 0.5 / 3);
  assert.equal(minimumArmTransitionSeconds(target, target), ARM_CONTROL_PERIOD_SECONDS);
});

test('transition speed input maps to a duration within the SDK execution limit', () => {
  const workspace = createArmMotionWorkspace();
  const from = workspace.keyframes[0].target_rad;
  const target = [...from];
  target[0] += 0.5;
  const duration = armTransitionDurationForSpeed(from, target, 0.25);
  assert.equal(duration, 2);
  assert.equal(armTransitionSpeedForDuration(from, target, duration), 0.25);
  assert.equal(armTransitionDurationForSpeed(from, target, 30), 0.5 / 30);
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
});

test('new arm workspaces use the default joint speed for pose transitions', () => {
  const target = [...createArmMotionWorkspace().keyframes[0].target_rad];
  target[0] += 0.6;
  const workspace = createArmMotionWorkspace('Default-speed motion', { targets: [target] });
  assert.equal(workspace.trajectory_profile, 'smoothstep');
  assert.equal(workspace.transitions[0].duration_seconds, (0.6 * 1.5) / ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND);
});

test('new motions ease in and out while Legacy recordings retain linear interpolation', () => {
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
  assert.ok(Math.abs(frames.at(-1).time - (4 + ARM_CONTROL_PERIOD_SECONDS + 0.5 / 3)) < 0.0001);
  assert.equal(frames.at(-1).kind, 'return');
  assert.equal(frames.at(-1).joints_rad[0], DEFAULT_ARM_POSE_RAD[0]);
  assert.ok(frames.some((frame) => frame.kind === 'hold'));
});

test('unsafe Legacy references can be previewed without becoming valid robot trajectories', () => {
  const workspace = createArmMotionWorkspace('Legacy reference');
  workspace.trajectory_profile = 'recorded_linear';
  workspace.keyframes[0].target_rad[3] = -0.9;

  assert.throws(() => buildArmMotionFrames(workspace), /self-collision and clearance check/);
  const previewFrames = buildArmMotionFrames(workspace, { allowUnsafePreview: true });
  assert.equal(previewFrames.at(-1).kind, 'return');
  assert.throws(() => createRobotTrajectoryTargets(workspace), /self-collision and clearance check/);
});

test('robot gesture test trajectory includes its repeat path and return to relaxed default', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].hold_seconds = 3;
  const trajectory = createRobotTrajectoryTargets(workspace);
  assert.equal(trajectory.target_rate_hz, ARM_SDK_TARGET_RATE_HZ);
  assert.equal(trajectory.ending_behavior, 'release_in_final');
  assert.equal(trajectory.targets.length, 4);
  assert.equal(trajectory.targets.at(-3).keyframe_id, 'keyframe-2');
  assert.equal(trajectory.targets.at(-3).hold_seconds, 3);
  assert.equal(trajectory.targets.at(-2).keyframe_id, workspace.keyframes[0].id);
  assert.equal(trajectory.targets.at(-2).kind, 'repeat');
  assert.equal(trajectory.targets.at(-2).hold_seconds, 0);
  assert.deepEqual(trajectory.targets.at(-1).target_rad, DEFAULT_ARM_POSE_RAD);
  assert.equal(trajectory.targets.at(-1).kind, 'return');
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

test('arm trajectory rejects elbow poses that are within joint limits but fail clearance checks', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].target_rad[3] = -0.9;
  assert.throws(
    () => validateArmMotionWorkspace(workspace),
    /Keyframe 2 fails the arm self-collision and clearance check/,
  );
});

test('arm trajectory rejects safe keyframes whose connecting path collides', () => {
  const first = [
    0.8349225622905807, 0.8612893787439557, -1.043680551849345, 0.6674618576008682, 1.8071769827805184,
    1.00521565493214, -1.104688732782382, -0.19674352474834533, 0.7929403376275612, 0.16837002746003904,
  ];
  const second = [
    -0.0463577180796908, 0.32466801507888343, -0.6929878416684884, 0.2947975628657371, 0.9332957954055283,
    -0.7912186634806155, -0.8966441667998074, 1.167165174795178, 0.7384714788306846, 0.5239724809010093,
  ];
  const workspace = createArmMotionWorkspace('Unsafe transition', { targets: [first, second] });

  assert.throws(
    () => validateArmMotionWorkspace(workspace),
    /transition passes through a self-collision/,
  );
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
