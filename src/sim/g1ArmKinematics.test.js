import assert from 'node:assert/strict';
import test from 'node:test';
import {
  getG1ArmTargetCollisionDetails,
  getG1ArmTransitionCollisionDetails,
  isG1ArmTransitionCollisionFree,
  isG1ArmTargetCollisionFree,
  getG1ArmHandPosition,
  mirrorG1ArmTarget,
  mirrorG1ArmTargetAcrossBody,
} from './g1ArmKinematics.js';

test('model collision geometry rejects body intersections without rejecting valid negative elbows', () => {
  const legacyBentElbow = [
    -0.7185711475799792, 2.1785455914898777, 0.0983606327911839, 0.5323149196183308, -1.524459803793294,
    -0.02025050242794668, -0.1362317821370902, -0.840479587697424, -0.2519681712690741, 0.4777821284877266,
  ];
  assert.equal(isG1ArmTargetCollisionFree(legacyBentElbow), true);
  const bodyIntersectionWithinJointLimits = [
    -1.36, -1.21, -0.25, 0.96, -1.42,
    0.35, -0.18, 0, 0.87, 0,
  ];
  assert.equal(isG1ArmTargetCollisionFree(bodyIntersectionWithinJointLimits), false);
  const [forearmCollision] = getG1ArmTargetCollisionDetails(bodyIntersectionWithinJointLimits)
    .filter((detail) => detail.parts.includes('torso') && detail.joint_indexes.includes(3));
  assert.deepEqual(forearmCollision.parts, ['left forearm', 'torso']);
  assert.deepEqual(forearmCollision.joint_indexes, [3]);
});

test('hand collision checks include the G1 leg and foot collision geometry', () => {
  const handCrossingLegs = [
    -1.2425643317052442, 0.43168739940999457, 1.9150288996841822, 0.8978247753019948, 0.04666037794366229,
    -0.0037377976996149087, -1.1211095783913179, 1.3821180823846206, -0.10928177281180973, 0.9551756851816422,
  ];

  assert.equal(isG1ArmTargetCollisionFree(handCrossingLegs), false);
});

test('full upper-arm capsules prevent hands from crossing into the opposite arm', () => {
  const handCrossingOppositeUpperArm = [
    2.444654100167196, -1.357997771371102, -1.182390462980459, 0.8556413643625258, -1.8842802947583142,
    -0.16604699323537275, 0.0692323958499057, 0.7196150483064714, -0.3872138996944823, 0.6641096405195701,
  ];

  assert.equal(isG1ArmTargetCollisionFree(handCrossingOppositeUpperArm), false);
});

test('intentional hand-to-hand contact is not treated as an arm collision', () => {
  const handsTogether = [
    -0.06531402468681335, 0.02278201282074997, -0.3835311532020569, -0.4140309989452362, -0.8966357707977295,
    -0.12307799607515335, -0.04254399985074997, 0.46806788444519043, -0.5127930045127869, -1.5092933177947998,
  ];

  assert.equal(isG1ArmTargetCollisionFree(handsTogether), true);
});

test('safe arm endpoints are rejected when their interpolated path crosses the body', () => {
  const from = [
    -0.17891647942317634, 0.7832003372370964, -2.5735696745105088, 1.0595697944315148, 0.47518926996689537,
    -3.059084550838359, -1.0487398433068302, 0.47218023349717253, 1.2725484295984726, 0.21968290555619818,
  ];
  const to = [
    0.23076100851539527, 0.19395108373314152, 0.36345297200605264, 0.6665399100219829, -1.8034540817959437,
    2.616664731465187, 0.08024796119467359, -1.8717916784500703, 0.9219647385308516, 1.0678073388821914,
  ];

  assert.equal(isG1ArmTargetCollisionFree(from), true);
  assert.equal(isG1ArmTargetCollisionFree(to), true);
  assert.equal(isG1ArmTransitionCollisionFree(from, to), false);
  const [pathCollision] = getG1ArmTransitionCollisionDetails(from, to);
  assert.deepEqual(pathCollision.parts, ['left hand', 'left hip']);
  assert.deepEqual(pathCollision.joint_indexes, [4]);
  assert.ok(pathCollision.progress > 0 && pathCollision.progress < 1);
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
