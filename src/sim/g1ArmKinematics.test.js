import assert from 'node:assert/strict';
import test from 'node:test';
import { getDuetArmPoseNames, getDuetArmPoseTarget } from './duetArmCatalog.js';
import {
  getG1ArmHandPosition,
  isG1ArmTransitionCollisionFree,
  isG1ArmTargetCollisionFree,
  mirrorG1ArmTarget,
} from './g1ArmKinematics.js';

function getPoseHand(poseName, side) {
  const pose = getDuetArmPoseTarget(poseName);
  return getG1ArmHandPosition(side, pose.slice(side === 'left' ? 0 : 5, side === 'left' ? 5 : 10));
}

test('face wave positions the hand beside the head and waves through the shoulder and elbow chain', () => {
  const inPose = getPoseHand('right_wave_face', 'right');
  const outPose = getPoseHand('right_wave_face_out', 'right');

  assert.ok(inPose.x > 0.3);
  assert.ok(inPose.z > 0.5);
  assert.ok(Math.abs(inPose.y) < 0.15);
  assert.ok(outPose.y < inPose.y - 0.1);
  const inJoints = getDuetArmPoseTarget('right_wave_face');
  assert.ok(inJoints[8] > 0.5, 'the active elbow remains visibly flexed');
});

test('clap poses bring both hands together at chest height', () => {
  const left = getPoseHand('both_clap_closed', 'left');
  const right = getPoseHand('both_clap_closed', 'right');

  assert.ok(left.distanceTo(right) < 0.1);
  assert.ok(left.z > 0.4 && right.z > 0.4);
});

test('high-five pose places the active palm high and out to the side', () => {
  const hand = getPoseHand('right_high_five', 'right');

  assert.ok(hand.y < -0.35);
  assert.ok(hand.z > 0.4);
});

test('kiss and cross-body poses reach their intended positions rather than saturating joint limits', () => {
  const kiss = getPoseHand('left_kiss', 'left');
  const crossBody = getPoseHand('left_arm_cross_body', 'left');

  assert.ok(kiss.distanceTo({ x: 0.4, y: 0.08, z: 0.5 }) < 0.02);
  assert.ok(crossBody.distanceTo({ x: 0.4, y: 0.06, z: 0.45 }) < 0.02);
});

test('all approved arm poses produce finite hand positions with articulated elbows', () => {
  for (const poseName of getDuetArmPoseNames()) {
    const pose = getDuetArmPoseTarget(poseName);
    for (const side of ['left', 'right']) {
      const offset = side === 'left' ? 0 : 5;
      const arm = pose.slice(offset, offset + 5);
      const hand = getG1ArmHandPosition(side, arm);

      assert.ok(hand.toArray().every(Number.isFinite), `${poseName} has a finite ${side} hand position`);
      assert.ok(arm[3] >= 0.25 && arm[3] <= 1.6, `${poseName} keeps the ${side} elbow articulated`);
    }
  }
});

test('approved catalog poses are collision-free while a torso-crossing target is rejected', () => {
  for (const poseName of getDuetArmPoseNames()) {
    assert.equal(
      isG1ArmTargetCollisionFree(getDuetArmPoseTarget(poseName)),
      true,
      poseName,
    );
  }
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
