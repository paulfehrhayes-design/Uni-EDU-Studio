import assert from 'node:assert/strict';
import test from 'node:test';
import { DEFAULT_ARM_POSE_RAD } from './g1ArmTrajectory.js';
import { parseArmPosePrompt } from './textToArmMotion.js';

test('parses multiple explicit arm-joint targets while keeping unspecified joints', () => {
  const result = parseArmPosePrompt(
    'Set left elbow to 45 degrees and right wrist roll to -0.2 radians',
    DEFAULT_ARM_POSE_RAD,
  );

  assert.equal(result.target_rad[3], Math.PI / 4);
  assert.equal(result.target_rad[9], -0.2);
  assert.equal(result.target_rad[0], DEFAULT_ARM_POSE_RAD[0]);
  assert.equal(result.assignments.length, 2);
});

test('parses waist yaw and rejects unsupported, duplicate, or out-of-range requests', () => {
  const result = parseArmPosePrompt('waist yaw to 20 degrees', DEFAULT_ARM_POSE_RAD);
  assert.equal(result.waist_yaw_rad, Math.PI / 9);

  assert.throws(
    () => parseArmPosePrompt('raise both arms high', DEFAULT_ARM_POSE_RAD),
    /explicit targets/,
  );
  assert.throws(
    () => parseArmPosePrompt('left elbow to 20 degrees and left elbow to 30 degrees', DEFAULT_ARM_POSE_RAD),
    /more than once/,
  );
  assert.throws(
    () => parseArmPosePrompt('left elbow to 200 degrees', DEFAULT_ARM_POSE_RAD),
    /between/,
  );
});
