import assert from 'node:assert/strict';
import test from 'node:test';
import {
  ARM_SDK_TARGET_RATE_HZ,
  buildArmMotionFrames,
  createArmMotionWorkspace,
  createRobotTrajectoryTargets,
  minimumArmTransitionSeconds,
  normalizeArmMotionWorkspace,
  promoteArmMotionFrame,
  validateArmMotionWorkspace,
} from './g1ArmTrajectory.js';

function twoPoseWorkspace() {
  const workspace = createArmMotionWorkspace('Two poses');
  const target = [...workspace.keyframes[0].target_rad];
  target[0] = 0.85;
  workspace.keyframes.push({
    id: 'keyframe-2',
    target_rad: target,
    transition_seconds: 1,
    hold_seconds: 2,
  });
  return workspace;
}

test('arm trajectory minimum duration follows the largest joint delta and safe speed', () => {
  const workspace = createArmMotionWorkspace();
  const target = [...workspace.keyframes[0].target_rad];
  target[0] += 0.5;
  assert.equal(minimumArmTransitionSeconds(workspace.keyframes[0].target_rad, target), 1);
});

test('arm motion preview interpolates transition and hold samples at the selected density', () => {
  const workspace = twoPoseWorkspace();
  workspace.preview_sample_hz = 5;
  const frames = buildArmMotionFrames(workspace);
  assert.equal(frames[0].time, 0);
  assert.equal(frames.at(-1).time, 4);
  assert.equal(frames.at(-1).joints_rad[0], workspace.keyframes[1].target_rad[0]);
  assert.ok(frames.some((frame) => frame.kind === 'hold'));
});

test('robot trajectory ends by holding the final pose then releasing arm control', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].hold_seconds = 3;
  const trajectory = createRobotTrajectoryTargets(workspace);
  assert.equal(trajectory.target_rate_hz, ARM_SDK_TARGET_RATE_HZ);
  assert.equal(trajectory.ending_behavior, 'release_in_final');
  assert.equal(trajectory.targets.length, 2);
  assert.equal(trajectory.targets.at(-1).keyframe_id, 'keyframe-2');
  assert.equal(trajectory.targets.at(-1).hold_seconds, 3);
  assert.deepEqual(trajectory.targets.at(-1).target_rad, workspace.keyframes[1].target_rad);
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

test('arm trajectory rejects impossible transition times and out-of-range values', () => {
  const workspace = twoPoseWorkspace();
  workspace.keyframes[1].transition_seconds = 0.1;
  assert.throws(() => buildArmMotionFrames(workspace), /too short/);
  workspace.keyframes[1].transition_seconds = 1;
  workspace.keyframes[1].target_rad[0] = 4;
  assert.throws(() => validateArmMotionWorkspace(workspace), /invalid joint values/);
});

test('arm workspaces support more than 32 editable poses up to the configured cap', () => {
  const workspace = createArmMotionWorkspace();
  const initialTarget = [...workspace.keyframes[0].target_rad];
  for (let index = 1; index < 128; index += 1) {
    workspace.keyframes.push({
      id: `keyframe-${index + 1}`,
      target_rad: [...initialTarget],
      transition_seconds: 0,
      hold_seconds: 1,
    });
  }
  assert.doesNotThrow(() => validateArmMotionWorkspace(workspace));
  workspace.keyframes.push({
    id: 'keyframe-over-limit',
    target_rad: [...initialTarget],
    transition_seconds: 0,
    hold_seconds: 1,
  });
  assert.throws(() => validateArmMotionWorkspace(workspace), /128 keyframes/);
});
