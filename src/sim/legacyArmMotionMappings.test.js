import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { buildLegacyArmMotionWorkspaces } from './legacyArmMotionMappings.js';
import {
  G1_ARM_JOINT_NAMES,
  getArmMotionSafetyDiagnostics,
  validateArmMotionWorkspace,
} from './g1ArmTrajectory.js';

const collection = JSON.parse(fs.readFileSync(
  new URL('../../g1-recorded-motions.json', import.meta.url),
  'utf8',
));

test('maps each Legacy capture and creates a flipped draft without changing recorded timing', () => {
  const workspaces = buildLegacyArmMotionWorkspaces(collection);
  assert.equal(workspaces.length, collection.recordings.length * 2);

  const clapRecording = collection.recordings.find((recording) => recording.name === 'Clap Legacy');
  const armIndexes = G1_ARM_JOINT_NAMES.map((name) => clapRecording.joint_names.indexOf(name));
  const clap = workspaces.find((workspace) => workspace.name === 'Clap Legacy');
  const flippedClap = workspaces.find((workspace) => workspace.name === 'Clap Legacy (Flipped)');

  assert.equal(clap.motion_type, 'gesture');
  assert.equal(clap.trajectory_profile, 'recorded_linear');
  assert.equal(clap.keyframes.length, clapRecording.frames.length);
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
  assert.doesNotThrow(() => validateArmMotionWorkspace(clap));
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

  const pose = workspaces.find((workspace) => workspace.name === 'Hands Up Legacy');
  const poseRecording = collection.recordings.find((recording) => recording.name === 'Hands Up Legacy');
  const poseIndexes = G1_ARM_JOINT_NAMES.map((name) => poseRecording.joint_names.indexOf(name));
  const poseStart = poseRecording.frames[0].positions_rad;
  const poseFrame = poseRecording.frames.reduce((farthest, frame) => {
    const delta = Math.max(...poseIndexes.map((jointIndex) => (
      Math.abs(frame.positions_rad[jointIndex] - poseStart[jointIndex])
    )));
    const farthestDelta = Math.max(...poseIndexes.map((jointIndex) => (
      Math.abs(farthest.positions_rad[jointIndex] - poseStart[jointIndex])
    )));
    return delta > farthestDelta ? frame : farthest;
  });
  assert.equal(pose.motion_type, 'pose');
  assert.equal(pose.keyframes.length, 1);
  assert.equal(pose.transitions[0].duration_seconds, poseFrame.time_s);
});

test('rejects unsupported recorded-motion collections with a clear error', () => {
  assert.throws(
    () => buildLegacyArmMotionWorkspaces({ ...collection, robot_model: 'unsupported' }),
    /supported Legacy G1/,
  );
});

test('reports every unsafe Legacy frame and the joints involved', () => {
  const xray = buildLegacyArmMotionWorkspaces(collection)
    .find((workspace) => workspace.name === 'X-ray then Release Legacy');
  const diagnostics = getArmMotionSafetyDiagnostics(xray);
  const firstUnsafeFrame = diagnostics[12];

  assert.deepEqual(
    firstUnsafeFrame.poseCollisionJointIndexes.map((index) => G1_ARM_JOINT_NAMES[index]),
    ['left_wrist_roll_joint', 'right_shoulder_yaw_joint', 'right_elbow_joint'],
  );
  assert.ok(firstUnsafeFrame.transitionCollisionJointIndexes.length > 0);
  assert.ok(diagnostics.slice(12).some(({ poseCollisionJointIndexes }) => (
    poseCollisionJointIndexes.length > 0
  )));
});
