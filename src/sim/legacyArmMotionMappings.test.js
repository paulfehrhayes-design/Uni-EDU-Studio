import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {
  buildLegacyArmMotionWorkspaces,
} from './legacyArmMotionMappings.js';
import {
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
  getArmMotionSafetyDiagnostics,
  getArmMotionTimeline,
  minimumArmTransitionSeconds,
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
  assert.ok(clap.keyframes.length < 43);
  assert.deepEqual(clap.return_samples, []);
  const sourceIndexForFrame = (frame) => Number(frame.id.split('-').at(-1)) - 1;
  const clapFrameFour = clap.keyframes.find((frame) => sourceIndexForFrame(frame) === 4);
  assert.deepEqual(
    clapFrameFour.target_rad,
    armIndexes.map((jointIndex, index) => (
      clapRecording.frames[4].positions_rad[jointIndex] + (index === 0 ? 0.01 : 0)
    )),
  );
  const rightElbowIndex = clapRecording.joint_names.indexOf('right_elbow_joint');
  const waistYawIndex = clapRecording.joint_names.indexOf('waist_yaw_joint');
  const clapFrameThree = clap.keyframes.find((frame) => sourceIndexForFrame(frame) === 3);
  assert.equal(
    clapFrameThree.target_rad[8],
    clapRecording.frames[3].positions_rad[rightElbowIndex],
  );
  assert.equal(
    clapFrameThree.waist_yaw_rad,
    clapRecording.frames[3].positions_rad[waistYawIndex],
  );
  assert.equal(
    flippedClap.keyframes.find((frame) => sourceIndexForFrame(frame) === 3).waist_yaw_rad,
    -clapFrameThree.waist_yaw_rad,
  );
  assert.doesNotThrow(() => validateArmMotionWorkspace(clap));
  assert.deepEqual(
    flippedClap.keyframes.find((frame) => sourceIndexForFrame(frame) === 4).target_rad,
    [
      clapFrameFour.target_rad[5],
      -clapFrameFour.target_rad[6],
      -clapFrameFour.target_rad[7],
      clapFrameFour.target_rad[8],
      -clapFrameFour.target_rad[9],
      clapFrameFour.target_rad[0],
      -clapFrameFour.target_rad[1],
      -clapFrameFour.target_rad[2],
      clapFrameFour.target_rad[3],
      -clapFrameFour.target_rad[4],
    ],
  );

  const pose = workspaces.find((workspace) => workspace.name === 'hands up');
  const poseRecording = collection.recordings.find(
    (recording) => recording.name === 'Hands Up Then Release Arms Legacy',
  );
  const poseFrame = poseRecording.frames[44];
  assert.equal(pose.motion_type, 'pose');
  assert.equal(pose.trajectory_profile, 'recorded_linear');
  assert.equal(pose.keyframes.length, 1);
  assert.deepEqual(
    pose.keyframes[0].target_rad,
    armIndexes.map((jointIndex) => poseFrame.positions_rad[jointIndex]),
  );

  const poseSources = [
    ['hands up', 'Hands Up Then Release Arms Legacy', 44, 46, 58, 0.079],
    ['high five', 'High Five Then Release Legacy', 16, 46, 55, 2.227],
    ['hug', 'Hug then Release Legacy', 36, 51, 63, 1.136],
    ['reject', 'Reject then Release Legacy', 13, 39, 48, 2.137],
    ['right hand up', 'Right Hand Up Then Release Legacy', 41, 44, 57, 0.180],
    ['shake hand', 'Shake Hands and Release Legacy', 43, 47, 58, 0.256],
    ['x-ray', 'X-ray then Release Legacy', 16, 41, 41, 6.630],
  ];
  for (const [
    action,
    recordingName,
    frameIndex,
    releaseStartIndex,
    restIndex,
    holdSeconds,
  ] of poseSources) {
    const source = collection.recordings.find((item) => item.name === recordingName);
    const mapped = workspaces.find((item) => item.name === action);
    const indexes = G1_ARM_JOINT_NAMES.map((jointName) => source.joint_names.indexOf(jointName));
    const selected = source.frames[frameIndex];
    const distanceFromStart = (frame) => Math.max(...indexes.map((index) => (
      Math.abs(frame.positions_rad[index] - source.frames[0].positions_rad[index])
    )));
    assert.equal(
      distanceFromStart(selected),
      Math.max(...source.frames.map(distanceFromStart)),
      `${action} manually selected sample must reach the captured pose`,
    );
    assert.deepEqual(
      mapped.keyframes[0].target_rad,
      indexes.map((index, jointIndex) => (
        selected.positions_rad[index]
        + (action === 'reject' && jointIndex === 6 ? -0.06 : 0)
        + (action === 'x-ray' && jointIndex === 1 ? 0.10 : 0)
      )),
      action,
    );
    assert.equal(mapped.keyframes[0].hold_seconds, holdSeconds, `${action} hold`);
    const expectedIncomingDuration = Math.max(
      selected.time_s,
      minimumArmTransitionSeconds(
      DEFAULT_ARM_POSE_RAD,
      mapped.keyframes[0].target_rad,
      'recorded_linear',
      0,
      mapped.keyframes[0].waist_yaw_rad ?? 0,
      ),
    );
    assert.equal(mapped.transitions[0].duration_seconds, expectedIncomingDuration, action);
    const rawReturnCount = restIndex - releaseStartIndex + 1;
    assert.ok(mapped.return_samples.length <= rawReturnCount, `${action} simplifies the captured release`);
    assert.ok(mapped.return_samples.length > 0, `${action} retains its authored return path`);
    let previousTarget = mapped.keyframes[0].target_rad;
    let previousWaistYaw = mapped.keyframes[0].waist_yaw_rad ?? 0;
    let previousReturnTime = selected.time_s + holdSeconds;
    for (const sample of mapped.return_samples) {
      const sampleIndex = Number(sample.id.split('-').at(-1)) - 1;
      assert.ok(sampleIndex >= releaseStartIndex && sampleIndex <= restIndex);
      assert.deepEqual(
        sample.target_rad,
        indexes.map((index, jointIndex) => (
          source.frames[sampleIndex].positions_rad[index]
          + (action === 'reject' && jointIndex === 6 ? -0.06 : 0)
          + (action === 'x-ray' && jointIndex === 1 ? 0.10 : 0)
        )),
      );
      assert.equal(
        sample.transition_seconds,
        Math.max(
          source.frames[sampleIndex].time_s - previousReturnTime,
          minimumArmTransitionSeconds(
            previousTarget,
            sample.target_rad,
            'recorded_linear',
            previousWaistYaw,
            sample.waist_yaw_rad ?? 0,
          ),
        ),
      );
      previousReturnTime = source.frames[sampleIndex].time_s;
      previousTarget = sample.target_rad;
      previousWaistYaw = sample.waist_yaw_rad ?? 0;
    }
    const timeline = getArmMotionTimeline(mapped);
    assert.equal(timeline.return_transitions.length, mapped.return_samples.length);
    assert.equal(
      timeline.return_transition.start_time_seconds,
      expectedIncomingDuration + holdSeconds
        + mapped.return_samples.reduce((total, sample) => total + sample.transition_seconds, 0),
      `${action} final alignment start`,
    );
    assert.ok(
      Math.abs(timeline.duration_seconds - (timeline.return_transition.start_time_seconds
        + mapped.return_transition_seconds)) < 1e-9,
      `${action} timeline includes the final alignment`,
    );
    assert.equal(
      mapped.return_transition_seconds,
      minimumArmTransitionSeconds(
        previousTarget,
        DEFAULT_ARM_POSE_RAD,
        'recorded_linear',
        previousWaistYaw,
        0,
      ),
      `${action} final alignment uses only the required safe duration`,
    );
  }
});

test('gesture mappings become reduced smooth trajectories from selected capture frames', () => {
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
    assert.equal(mapped.trajectory_profile, 'recorded_linear', `${action} authored profile`);
    assert.ok(mapped.keyframes.length < endFrameIndex + 1, `${action} is reduced to authored keyframes`);
    assert.deepEqual(mapped.return_samples, [], `${action} has no raw return samples`);
    assert.ok(
      Math.max(...mapped.keyframes.at(-1).target_rad.map((value, index) => (
        Math.abs(value - (
          source.frames[0].positions_rad[indexes[index]]
          + (action === 'clap' && index === 0 ? 0.01 : 0)
        ))
      ))) < 0.12,
      `${action} ends near the captured rest position`,
    );
    for (const [keyframeIndex, keyframe] of mapped.keyframes.entries()) {
      const sourceIndex = Number(keyframe.id.split('-').at(-1)) - 1;
      assert.ok(sourceIndex > 0 && sourceIndex <= endFrameIndex, `${action} uses only its selected motion`);
      assert.deepEqual(
        keyframe.target_rad,
        indexes.map((jointIndex, index) => (
          source.frames[sourceIndex].positions_rad[jointIndex]
          + (action === 'clap' && index === 0 ? 0.01 : 0)
          + (action === 'right kiss' && index === 8 ? 0.01 : 0)
          + (action === 'two-hand kiss' && index === 8 ? 0.07 : 0)
        )),
        `${action} simplified source sample ${sourceIndex}`,
      );
      const fromTarget = keyframeIndex === 0
        ? DEFAULT_ARM_POSE_RAD
        : mapped.keyframes[keyframeIndex - 1].target_rad;
      const fromWaistYaw = keyframeIndex === 0
        ? 0
        : mapped.keyframes[keyframeIndex - 1].waist_yaw_rad ?? 0;
      const sourceTime = source.frames[sourceIndex].time_s;
      const previousTime = keyframeIndex === 0
        ? 0
        : source.frames[Number(mapped.keyframes[keyframeIndex - 1].id.split('-').at(-1)) - 1].time_s;
      assert.equal(
        mapped.transitions[keyframeIndex].duration_seconds,
        Math.max(
          sourceTime - previousTime,
          minimumArmTransitionSeconds(
            fromTarget,
            keyframe.target_rad,
            'recorded_linear',
            fromWaistYaw,
            keyframe.waist_yaw_rad ?? 0,
          ),
        ),
        `${action} custom transition ${keyframeIndex}`,
      );
      assert.equal(keyframe.hold_seconds, 0, `${action} has no extra gesture pauses`);
    }
    assert.equal(getArmMotionTimeline(mapped).return_transitions.length, 0);
    assert.equal(
      mapped.return_transition_seconds,
      minimumArmTransitionSeconds(
        mapped.keyframes.at(-1).target_rad,
        DEFAULT_ARM_POSE_RAD,
        'recorded_linear',
        mapped.keyframes.at(-1).waist_yaw_rad ?? 0,
        0,
      ),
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

test('all recording-derived custom actions pass editor safety checks after minimal corrections', () => {
  const workspaces = buildLegacyArmMotionWorkspaces(collection);
  assert.equal(new Set(workspaces.map((workspace) => workspace.source_recording.id)).size, 26);
  for (const workspace of workspaces) {
    assert.doesNotThrow(
      () => validateArmMotionWorkspace(workspace),
      `${workspace.name} should be ready for physical validation`,
    );
    assert.ok(
      getArmMotionSafetyDiagnostics(workspace).every((diagnostic) => (
        diagnostic.invalidJointIndexes.length === 0
        && diagnostic.poseCollisionJointIndexes.length === 0
        && diagnostic.transitionCollisionJointIndexes.length === 0
        && diagnostic.repeatCollisionJointIndexes.length === 0
        && diagnostic.returnCollisionJointIndexes.length === 0
      )),
      `${workspace.name} should have no safety warnings`,
    );
  }
});
