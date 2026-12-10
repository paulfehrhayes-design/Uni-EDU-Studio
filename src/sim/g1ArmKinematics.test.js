import assert from 'node:assert/strict';
import test from 'node:test';
import {
  isG1ArmTransitionCollisionFree,
  isG1ArmTargetCollisionFree,
  mirrorG1ArmTarget,
  mirrorG1ArmTargetAcrossBody,
} from './g1ArmKinematics.js';

test('arm targets crossing the torso or intersecting the body are rejected', () => {
  const throughTorso = [0, 0, 0, -1, 0, 0.35, -0.18, 0, 0.87, 0];
  assert.equal(isG1ArmTargetCollisionFree(throughTorso), false);
  const bodyIntersectionWithinJointLimits = [
    -1.36, -1.21, -0.25, 0.96, -1.42,
    0.35, -0.18, 0, 0.87, 0,
  ];
  assert.equal(isG1ArmTargetCollisionFree(bodyIntersectionWithinJointLimits), false);
});

test('safe arm endpoints are rejected when their interpolated path crosses the body', () => {
  const from = [
    0.8349225622905807, 0.8612893787439557, -1.043680551849345, 0.6674618576008682, 1.8071769827805184,
    1.00521565493214, -1.104688732782382, -0.19674352474834533, 0.7929403376275612, 0.16837002746003904,
  ];
  const to = [
    -0.0463577180796908, 0.32466801507888343, -0.6929878416684884, 0.2947975628657371, 0.9332957954055283,
    -0.7912186634806155, -0.8966441667998074, 1.167165174795178, 0.7384714788306846, 0.5239724809010093,
  ];

  assert.equal(isG1ArmTargetCollisionFree(from), true);
  assert.equal(isG1ArmTargetCollisionFree(to), true);
  assert.equal(isG1ArmTransitionCollisionFree(from, to), false);
});

test('arm mirroring copies either source arm with the correct left-right sign changes', () => {
  const target = [0.2, 0.3, 0.4, 0.5, 0.6, -0.3, -0.4, -0.5, 0.8, 0.9];
  assert.deepEqual(
    mirrorG1ArmTarget(target, 'left'),
    [0.2, 0.3, 0.4, 0.5, 0.6, 0.2, -0.3, -0.4, 0.5, -0.6],
  );
  assert.deepEqual(
    mirrorG1ArmTarget(target, 'right'),
    [-0.3, 0.4, 0.5, 0.8, -0.9, -0.3, -0.4, -0.5, 0.8, 0.9],
  );
  assert.throws(() => mirrorG1ArmTarget(target, 'both'), /left or right/);
});

test('arm mirroring across the body swaps and reflects both arms', () => {
  const target = [0.2, 0.3, 0.4, 0.5, 0.6, -0.3, -0.4, -0.5, 0.8, 0.9];
  assert.deepEqual(
    mirrorG1ArmTargetAcrossBody(target),
    [-0.3, 0.4, 0.5, 0.8, -0.9, 0.2, -0.3, -0.4, 0.5, -0.6],
  );
  assert.deepEqual(target, [0.2, 0.3, 0.4, 0.5, 0.6, -0.3, -0.4, -0.5, 0.8, 0.9]);
});
