import assert from 'node:assert/strict';
import test from 'node:test';
import {
  clampG1ArmJointPosition,
  G1_ARM_JOINT_LIMITS,
  normalizeG1ArmTarget,
  applyG1ArmJointDelta,
  roundG1ArmJointPosition,
} from './g1ArmJointLimits.js';

test('arm joint angle input clamps values to the modeled physical range', () => {
  assert.equal(clampG1ArmJointPosition(0, -4), G1_ARM_JOINT_LIMITS[0][0]);
  assert.equal(clampG1ArmJointPosition(6, 2), G1_ARM_JOINT_LIMITS[6][1]);
  assert.equal(clampG1ArmJointPosition(3, 0.75), 0.75);
});

test('arm target normalization clamps every joint and rejects invalid targets', () => {
  const target = G1_ARM_JOINT_LIMITS.map(([, maximum]) => maximum + 1);
  const normalized = normalizeG1ArmTarget(target);
  normalized.forEach((position, index) => {
    assert.equal(position, G1_ARM_JOINT_LIMITS[index][1]);
  });
  assert.throws(() => normalizeG1ArmTarget([0]), /exactly 10/);
  assert.throws(
    () => normalizeG1ArmTarget([Number.NaN, ...G1_ARM_JOINT_LIMITS.slice(1).map(([, maximum]) => maximum)]),
    /finite/,
  );
});

test('3D arm drag delta cannot move outside its modeled joint range', () => {
  const target = G1_ARM_JOINT_LIMITS.map(([, maximum]) => maximum);
  const changed = applyG1ArmJointDelta(target, 6, 1);
  assert.equal(changed[6], G1_ARM_JOINT_LIMITS[6][1]);
  assert.equal(applyG1ArmJointDelta(target, 6, -0.1)[6], G1_ARM_JOINT_LIMITS[6][1] - 0.1);
});

test('typed joint positions round to hundredths without crossing the robot limits', () => {
  assert.equal(roundG1ArmJointPosition(0, 0.756), 0.76);
  assert.equal(roundG1ArmJointPosition(0, -3.0892), -3.08);
  assert.equal(roundG1ArmJointPosition(0, 2.6704), 2.67);
  assert.equal(roundG1ArmJointPosition(0, Number.NaN), Number.NaN);
});
