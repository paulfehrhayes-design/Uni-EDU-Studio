import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { buildLegacyArmMotionWorkspaces } from './legacyArmMotionMappings.js';
import {
  G1_ARM_JOINT_NAMES,
  getArmMotionSafetyDiagnostics,
  getArmMotionTimeline,
  validateArmMotionWorkspace,
} from './g1ArmTrajectory.js';

const collection = JSON.parse(fs.readFileSync(
  new URL('../../g1-recorded-motions.json', import.meta.url),
  'utf8',
));

test('uses manually checked Legacy recordings and action types', () => {
  const workspaces = buildLegacyArmMotionWorkspaces(collection);
  assert.equal(workspaces.length, 26);
  const expectedTypes = {
    clap: 'gesture',
    'face wave': 'gesture',
    'hands up': 'pose',
    'high five': 'pose',
    'high wave': 'gesture',
    hug: 'pose',
    'left kiss': 'gesture',
    reject: 'pose',
    'right hand up': 'pose',
    'right kiss': 'gesture',
    'shake hand': 'pose',
    'two-hand kiss': 'gesture',
    'x-ray': 'pose',
  };
  for (const [action, type] of Object.entries(expectedTypes)) {
    const workspace = workspaces.find((item) => item.name === action);
    assert.ok(workspace, `missing manually mapped ${action}`);
    assert.equal(workspace.motion_type, type, `${action} type`);
    assert.ok(workspaces.some((item) => item.name === `${action} (Flipped)`));
  }

  const clapRecording = collection.recordings.find((recording) => recording.name === 'Clap Legacy');
  const armIndexes = G1_ARM_JOINT_NAMES.map((name) => clapRecording.joint_names.indexOf(name));
  const clap = workspaces.find((workspace) => workspace.name === 'clap');
  const flippedClap = workspaces.find((workspace) => workspace.name === 'clap (Flipped)');

  assert.equal(clap.motion_type, 'gesture');
  assert.equal(clap.trajectory_profile, 'recorded_linear');
  assert.equal(clap.keyframes.length, 43);
  assert.deepEqual(
    clap.keyframes[4].target_rad,
    armIndexes.map((jointIndex) => clapRecording.frames[4].positions_rad[jointIndex]),
  );
  assert.equal(
    clap.transitions[4].duration_seconds,
    clapRecording.frames[4].time_s - clapRecording.frames[3].time_s,
  );
  const rightElbowIndex = clapRecording.joint_names.indexOf('right_elbow_joint');
  const waistYawIndex = clapRecording.joint_names.indexOf('waist_yaw_joint');
  assert.equal(clap.keyframes[9].target_rad[8], clapRecording.frames[9].positions_rad[rightElbowIndex]);
  assert.equal(clap.keyframes[9].waist_yaw_rad, clapRecording.frames[9].positions_rad[waistYawIndex]);
  assert.equal(
    flippedClap.keyframes[9].waist_yaw_rad,
    -clapRecording.frames[9].positions_rad[waistYawIndex],
  );
  assert.throws(() => validateArmMotionWorkspace(clap), /Keyframe \d+ fails the arm self-collision and clearance check/);
  assert.deepEqual(
    flippedClap.keyframes[4].target_rad,
    [
      clap.keyframes[4].target_rad[5],
      -clap.keyframes[4].target_rad[6],
      -clap.keyframes[4].target_rad[7],
      clap.keyframes[4].target_rad[8],
      -clap.keyframes[4].target_rad[9],
      clap.keyframes[4].target_rad[0],
      -clap.keyframes[4].target_rad[1],
      -clap.keyframes[4].target_rad[2],
      clap.keyframes[4].target_rad[3],
      -clap.keyframes[4].target_rad[4],
    ],
  );

  const pose = workspaces.find((workspace) => workspace.name === 'hands up');
  const poseRecording = collection.recordings.find(
    (recording) => recording.name === 'Hands Up Then Release Arms Legacy',
  );
  const poseFrame = poseRecording.frames[44];
  assert.equal(pose.motion_type, 'pose');
  assert.equal(pose.keyframes.length, 1);
  assert.equal(pose.transitions[0].duration_seconds, poseFrame.time_s);
  assert.deepEqual(
    pose.keyframes[0].target_rad,
    armIndexes.map((jointIndex) => poseFrame.positions_rad[jointIndex]),
  );

  const poseSources = [
    ['hands up', 'Hands Up Then Release Arms Legacy', 44, 46, 58, 0.079, 0.074],
    ['high five', 'High Five Then Release Legacy', 16, 46, 55, 2.227, 0.072],
    ['hug', 'Hug then Release Legacy', 36, 51, 63, 1.136, 0.075],
    ['reject', 'Reject then Release Legacy', 13, 39, 48, 2.137, 0.752],
    ['right hand up', 'Right Hand Up Then Release Legacy', 41, 44, 57, 0.180, 0.078],
    ['shake hand', 'Shake Hands and Release Legacy', 43, 47, 58, 0.256, 0.077],
    ['x-ray', 'X-ray then Release Legacy', 16, 41, 41, 6.630, 0.500],
  ];
  for (const [
    action,
    recordingName,
    frameIndex,
    releaseIndex,
    restIndex,
    holdSeconds,
    firstReleaseSeconds,
  ] of poseSources) {
    const source = collection.recordings.find((item) => item.name === recordingName);
    const mapped = workspaces.find((item) => item.name === action);
    const indexes = G1_ARM_JOINT_NAMES.map((jointName) => source.joint_names.indexOf(jointName));
    const selected = source.frames[frameIndex];
    const distanceFromStart = (frame) => Math.max(...indexes.map((index) => (
      Math.abs(frame.positions_rad[index] - source.frames[0].positions_rad[index])
    )));
    assert.equal(mapped.transitions[0].duration_seconds, selected.time_s, action);
    assert.equal(
      distanceFromStart(selected),
      Math.max(...source.frames.map(distanceFromStart)),
      `${action} manually selected sample must reach the captured pose`,
    );
    assert.deepEqual(
      mapped.keyframes[0].target_rad,
      indexes.map((index) => selected.positions_rad[index]),
      action,
    );
    assert.equal(mapped.keyframes[0].hold_seconds, holdSeconds, `${action} hold`);
    const expectedSamples = source.frames
      .slice(releaseIndex, restIndex + 1)
      .map((frame, offset) => ({
        frame,
        transitionSeconds: offset === 0
          ? firstReleaseSeconds
          : frame.time_s - source.frames[releaseIndex + offset - 1].time_s,
      }));
    assert.equal(mapped.return_samples.length, expectedSamples.length, `${action} release sample count`);
    expectedSamples.forEach(({ frame, transitionSeconds }, index) => {
      assert.deepEqual(
        mapped.return_samples[index].target_rad,
        indexes.map((jointIndex) => frame.positions_rad[jointIndex]),
        `${action} release sample ${index + 1}`,
      );
      assert.equal(
        mapped.return_samples[index].transition_seconds,
        transitionSeconds,
        `${action} release sample ${index + 1} timing`,
      );
    });
    const timeline = getArmMotionTimeline(mapped);
    assert.equal(timeline.return_transitions.length, expectedSamples.length, `${action} preview release count`);
    assert.equal(
      timeline.return_transition.start_time_seconds,
      selected.time_s + holdSeconds + expectedSamples.reduce(
        (total, sample) => total + sample.transitionSeconds,
        0,
      ),
      `${action} final alignment start`,
    );
    assert.ok(
      Math.abs(timeline.duration_seconds - (timeline.return_transition.start_time_seconds
        + mapped.return_transition_seconds)) < 1e-9,
      `${action} timeline includes the final alignment`,
    );
  }
});

test('gesture mappings end at manually selected rest frames and exclude capture idle tails', () => {
  const workspaces = buildLegacyArmMotionWorkspaces(collection);
  const sources = [
    ['clap', 'Clap Legacy', 42],
    ['face wave', 'Face Wave Legacy', 41],
    ['high wave', 'High Wave Legacy', 81],
    ['left kiss', 'Left Kiss Legacy', 48],
    ['right kiss', 'Right Kiss Legacy', 54],
    ['two-hand kiss', 'Two Hand Kiss Legacy', 48],
  ];
  for (const [action, recordingName, endFrameIndex] of sources) {
    const source = collection.recordings.find((item) => item.name === recordingName);
    const mapped = workspaces.find((item) => item.name === action);
    const indexes = G1_ARM_JOINT_NAMES.map((jointName) => source.joint_names.indexOf(jointName));
    assert.equal(mapped.motion_type, 'gesture', action);
    assert.equal(mapped.keyframes.length, endFrameIndex + 1, `${action} manually selected end`);
    for (let index = 0; index <= endFrameIndex; index += 1) {
      assert.deepEqual(
        mapped.keyframes[index].target_rad,
        indexes.map((jointIndex) => source.frames[index].positions_rad[jointIndex]),
        `${action} source sample ${index}`,
      );
      if (index > 0) {
        const from = source.frames[index - 1];
        const to = source.frames[index];
        const maximumDelta = Math.max(
          ...indexes.map((jointIndex) => (
            Math.abs(to.positions_rad[jointIndex] - from.positions_rad[jointIndex])
          )),
        );
        const sourceInterval = to.time_s - from.time_s;
        assert.ok(
          Math.abs(
            mapped.transitions[index].duration_seconds
              - Math.max(sourceInterval, maximumDelta / 30),
          ) < 1e-9,
          `${action} source interval ${index}`,
        );
      }
    }
    const lastTarget = mapped.keyframes.at(-1).target_rad;
    const initialTarget = indexes.map((jointIndex) => source.frames[0].positions_rad[jointIndex]);
    assert.ok(
      Math.max(...lastTarget.map((value, index) => (
        Math.abs(value - initialTarget[index])
      ))) < 0.12,
      `${action} manually selected endpoint is relaxed`,
    );
    assert.ok(
      getArmMotionTimeline(mapped).duration_seconds < source.frames.at(-1).time_s - 0.5,
      `${action} excludes its inactive captured tail`,
    );
  }
});

test('rejects unsupported recorded-motion collections with a clear error', () => {
  assert.throws(
    () => buildLegacyArmMotionWorkspaces({ ...collection, robot_model: 'unsupported' }),
    /supported Legacy G1/,
  );
  assert.throws(
    () => buildLegacyArmMotionWorkspaces({
      ...collection,
      recordings: collection.recordings.map((recording) => (
        recording.name === 'Clap Legacy'
          ? { ...recording, command: 'robot.arm_action("face wave")' }
          : recording
      )),
    }),
    /manually reviewed action mapping/,
  );
});

test('reports every unsafe Legacy frame and the joints involved', () => {
  const xray = buildLegacyArmMotionWorkspaces(collection)
    .find((workspace) => workspace.name === 'x-ray');
  const diagnostics = getArmMotionSafetyDiagnostics(xray);
  const firstUnsafeFrame = diagnostics[0];

  assert.deepEqual(
    firstUnsafeFrame.poseCollisionJointIndexes.map((index) => G1_ARM_JOINT_NAMES[index]),
    ['left_wrist_roll_joint', 'right_shoulder_yaw_joint', 'right_elbow_joint'],
  );
  assert.ok(firstUnsafeFrame.transitionCollisionJointIndexes.length > 0);
  assert.ok(firstUnsafeFrame.returnCollisionJointIndexes.length > 0);
});
