import assert from 'node:assert/strict';
import test from 'node:test';
import {
  isG1ArmTransitionCollisionFree,
  isG1ArmTargetCollisionFree,
  getG1ArmHandPosition,
  mirrorG1ArmTarget,
  mirrorG1ArmTargetAcrossBody,
} from './g1ArmKinematics.js';

test('model collision geometry rejects body intersections without rejecting valid negative elbows', () => {
  const legacyBentElbow = [0, 0, 0, -1, 0, 0.35, -0.18, 0, 0.87, 0];
  assert.equal(isG1ArmTargetCollisionFree(legacyBentElbow), true);
  const bodyIntersectionWithinJointLimits = [
    -1.36, -1.21, -0.25, 0.96, -1.42,
    0.35, -0.18, 0, 0.87, 0,
  ];
  assert.equal(isG1ArmTargetCollisionFree(bodyIntersectionWithinJointLimits), false);
});

test('safe arm endpoints are rejected when their interpolated path crosses the body', () => {
  const from = [
    -2.6387624205835163, -0.16749841105891394, -2.567105369204655, -0.2859221752244049, 0.6076342563331125,
    0.6918672302784401, -0.5308308464521543, -1.0842750067776068, -0.8441541478503496, -0.011344014201313257,
  ];
  const to = [
    1.503431018451229, -0.26484359332593166, 0.5955426988005637, -0.636460356770549, -0.1646409305557608,
    -1.4100507802190259, 0.39235709491185844, -0.21459447645116603, -0.961234364756383, 0.2916788547672331,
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

test('waist yaw rotates the upper-body arm chain and participates in collision checks', () => {
  const defaultPose = [0.35, 0.18, 0, 0.87, 0, 0.35, -0.18, 0, 0.87, 0];
  const handAtCenter = getG1ArmHandPosition('left', defaultPose.slice(0, 5));
  const handWithWaistYaw = getG1ArmHandPosition('left', defaultPose.slice(0, 5), 0.5);

  assert.ok(handAtCenter.distanceTo(handWithWaistYaw) > 0.05);
  assert.equal(isG1ArmTargetCollisionFree(defaultPose, 0), true);
  assert.equal(isG1ArmTargetCollisionFree(defaultPose, 0.5), true);
});

test('arm mirroring across the body swaps and reflects both arms', () => {
  const target = [0.2, 0.3, 0.4, 0.5, 0.6, -0.3, -0.4, -0.5, 0.8, 0.9];
  assert.deepEqual(
    mirrorG1ArmTargetAcrossBody(target),
    [-0.3, 0.4, 0.5, 0.8, -0.9, 0.2, -0.3, -0.4, 0.5, -0.6],
  );
  assert.deepEqual(target, [0.2, 0.3, 0.4, 0.5, 0.6, -0.3, -0.4, -0.5, 0.8, 0.9]);
});
