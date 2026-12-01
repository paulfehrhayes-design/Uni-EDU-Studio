import assert from 'node:assert/strict';
import test from 'node:test';
import {
  clampG1ArmJointPosition,
  G1_ARM_JOINT_LIMITS,
} from './g1ArmJointLimits.js';

test('arm joint angle input clamps values to the modeled physical range', () => {
  assert.equal(clampG1ArmJointPosition(0, -4), G1_ARM_JOINT_LIMITS[0][0]);
  assert.equal(clampG1ArmJointPosition(6, 2), G1_ARM_JOINT_LIMITS[6][1]);
  assert.equal(clampG1ArmJointPosition(3, 0.75), 0.75);
});
