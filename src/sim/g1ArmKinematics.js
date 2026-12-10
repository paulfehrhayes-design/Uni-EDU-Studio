import * as THREE from 'three';
import { G1_MODEL_INFO } from './g1ModelRuntime.js';

export const G1_ARM_ELBOW_CLEARANCE_RANGE_RAD = Object.freeze([0.25, 1.6]);

const ARM_JOINTS = ['shoulder_pitch_joint', 'shoulder_roll_joint', 'shoulder_yaw_joint', 'elbow_joint'];
const HAND_LINKS = {
  left: 'left_wrist_roll_rubber_hand',
  right: 'right_wrist_roll_rubber_hand',
};
const JOINTS_BY_CHILD = new Map(G1_MODEL_INFO.jointDetails.map((joint) => [joint.child, joint]));
const ARM_CHAINS = Object.fromEntries(Object.entries(HAND_LINKS).map(([side, handLink]) => {
  const chain = [];
  let link = handLink;
  while (link !== 'pelvis') {
    const joint = JOINTS_BY_CHILD.get(link);
    if (!joint) throw new Error(`G1 arm model has no parent joint for ${link}.`);
    chain.push(joint);
    link = joint.parent;
  }
  return [side, chain.reverse()];
}));

function getOriginTransform(joint) {
  const [x, y, z] = joint.origin.split(/\s+/).map(Number);
  const [roll, pitch, yaw] = joint.originRpy.split(/\s+/).map(Number);
  const rotation = new THREE.Quaternion().setFromEuler(new THREE.Euler(roll, pitch, yaw, 'XYZ'));
  return new THREE.Matrix4().compose(
    new THREE.Vector3(x, y, z),
    rotation,
    new THREE.Vector3(1, 1, 1),
  );
}

function getArmJointName(side, suffix) {
  return `${side}_${suffix}`;
}

function getArmLinkPoints(side, angles) {
  const transform = new THREE.Matrix4();
  const points = [];
  for (const joint of ARM_CHAINS[side]) {
    transform.multiply(getOriginTransform(joint));
    if (joint.type !== 'revolute') continue;
    const [x, y, z] = joint.axis.split(/\s+/).map(Number);
    const angle = angles[getArmJointName(side, joint.name.slice(side.length + 1))] || 0;
    transform.multiply(new THREE.Matrix4().makeRotationFromQuaternion(
      new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(x, y, z).normalize(), angle),
    ));
    if (joint.name.startsWith(`${side}_`)) {
      points.push(new THREE.Vector3().setFromMatrixPosition(transform));
    }
  }
  points.push(new THREE.Vector3(0.2, 0, 0).applyMatrix4(transform));
  return points;
}

function getHandPosition(side, angles) {
  return getArmLinkPoints(side, angles).at(-1);
}

function clamp(value, [minimum, maximum]) {
  return Math.max(minimum, Math.min(maximum, value));
}

function solveLinearSystem(matrix, vector) {
  const rows = matrix.map((row, index) => [...row, vector[index]]);
  for (let column = 0; column < 3; column += 1) {
    let pivot = column;
    for (let row = column + 1; row < 3; row += 1) {
      if (Math.abs(rows[row][column]) > Math.abs(rows[pivot][column])) pivot = row;
    }
    if (Math.abs(rows[pivot][column]) < 1e-12) return [0, 0, 0];
    [rows[column], rows[pivot]] = [rows[pivot], rows[column]];
    const divisor = rows[column][column];
    for (let index = column; index < 4; index += 1) rows[column][index] /= divisor;
    for (let row = 0; row < 3; row += 1) {
      if (row === column) continue;
      const factor = rows[row][column];
      for (let index = column; index < 4; index += 1) rows[row][index] -= factor * rows[column][index];
    }
  }
  return rows.map((row) => row[3]);
}

export function getG1ArmHandPosition(side, target) {
  const angles = {};
  ARM_JOINTS.forEach((suffix, index) => {
    angles[getArmJointName(side, suffix)] = target[index] || 0;
  });
  angles[getArmJointName(side, 'wrist_roll_joint')] = target[4] || 0;
  return getHandPosition(side, angles);
}

function solveArmTargetFromSeed(side, handTarget, seed, jointWorkspace) {
  const names = ARM_JOINTS.map((suffix) => getArmJointName(side, suffix));
  const angles = Object.fromEntries(names.map((name, index) => [name, seed[index] || 0]));
  const preferred = Object.fromEntries(names.map((name, index) => [name, seed[index] || 0]));
  const target = new THREE.Vector3(...handTarget);
  const step = 1e-4;
  const damping = 0.04;

  for (let iteration = 0; iteration < 80; iteration += 1) {
    const position = getHandPosition(side, angles);
    const error = target.clone().sub(position);
    if (error.length() < 0.002) break;

    const jacobian = [[], [], []];
    names.forEach((name, index) => {
      angles[name] += step;
      const moved = getHandPosition(side, angles);
      angles[name] -= step;
      const derivative = moved.sub(position).multiplyScalar(1 / step);
      jacobian[0][index] = derivative.x;
      jacobian[1][index] = derivative.y;
      jacobian[2][index] = derivative.z;
    });

    const normal = Array.from({ length: 3 }, (_, row) => (
      Array.from({ length: 3 }, (_, column) => (
        jacobian[row].reduce((sum, value, index) => sum + value * jacobian[column][index], 0)
        + (row === column ? damping * damping : 0)
      ))
    ));
    const correction = solveLinearSystem(normal, error.toArray());
    const preferenceDelta = names.map((name) => preferred[name] - angles[name]);
    const taskPreference = jacobian.map((row) => row.reduce(
      (sum, value, index) => sum + value * preferenceDelta[index],
      0,
    ));
    const taskCorrection = solveLinearSystem(normal, taskPreference);
    names.forEach((name, index) => {
      const delta = jacobian.reduce((sum, row, axis) => sum + row[index] * correction[axis], 0);
      const projectedPreference = preferenceDelta[index] - jacobian.reduce(
        (sum, row, axis) => sum + row[index] * taskCorrection[axis],
        0,
      );
      angles[name] = clamp(
        angles[name] + clamp(delta + projectedPreference * 0.2, [-0.15, 0.15]),
        jointWorkspace[index],
      );
    });
  }

  return [
    ...names.map((name) => angles[name]),
    seed[4] || 0,
  ];
}

export function solveG1ArmHandTarget(side, handTarget, seed, jointWorkspace) {
  const candidates = [
    seed,
    [-1.3, 0.3, 0, 0.55, seed[4] || 0],
    [-1.3, 0.8, -0.4, 0.6, seed[4] || 0],
    [-1.3, 0.5, 0.5, 0.6, seed[4] || 0],
    [-1, -0.15, 0.5, 0.6, seed[4] || 0],
    [-1.2, 0.96, -0.55, 0.25, seed[4] || 0],
  ];
  let best;
  let bestError = Infinity;

  for (const candidate of candidates) {
    const solution = solveArmTargetFromSeed(side, handTarget, candidate, jointWorkspace);
    const position = getG1ArmHandPosition(side, solution);
    const error = position.distanceTo(new THREE.Vector3(...handTarget));
    if (error < bestError) {
      best = solution;
      bestError = error;
    }
    if (error < 0.003) break;
  }

  if (bestError > 0.04) {
    throw new Error(`G1 ${side} arm cannot reach hand target ${handTarget.join(', ')} within 4 cm (error: ${bestError.toFixed(3)} m).`);
  }
  return best;
}

export function mirrorG1ArmTarget(target, sourceSide) {
  if (!Array.isArray(target) || target.length !== 10 || target.some((value) => !Number.isFinite(value))) {
    throw new Error('Arm target must contain ten finite joint values before mirroring.');
  }
  if (sourceSide !== 'left' && sourceSide !== 'right') {
    throw new Error('Arm mirroring source must be left or right.');
  }

  const sourceOffset = sourceSide === 'left' ? 0 : 5;
  const destinationOffset = sourceSide === 'left' ? 5 : 0;
  const mirrored = [...target];
  const signs = [1, -1, -1, 1, -1];
  signs.forEach((sign, index) => {
    mirrored[destinationOffset + index] = target[sourceOffset + index] * sign;
  });
  return mirrored;
}

export function mirrorG1ArmTargetAcrossBody(target) {
  const mirroredFromRight = mirrorG1ArmTarget(target, 'right');
  const mirroredFromLeft = mirrorG1ArmTarget(target, 'left');
  return [
    ...mirroredFromRight.slice(0, 5),
    ...mirroredFromLeft.slice(5),
  ];
}

function segmentDistance(startA, endA, startB, endB) {
  const directionA = endA.clone().sub(startA);
  const directionB = endB.clone().sub(startB);
  const between = startA.clone().sub(startB);
  const lengthA = directionA.lengthSq();
  const lengthB = directionB.lengthSq();
  const cross = directionA.dot(directionB);
  const dotA = directionA.dot(between);
  const dotB = directionB.dot(between);
  const denominator = lengthA * lengthB - cross * cross;
  let amountA = 0;
  let amountB = 0;

  if (lengthA > 1e-12 && lengthB > 1e-12) {
    amountA = denominator > 1e-12
      ? clamp((cross * dotB - dotA * lengthB) / denominator, [0, 1])
      : 0;
    amountB = (cross * amountA + dotB) / lengthB;
    if (amountB < 0) {
      amountB = 0;
      amountA = clamp(-dotA / lengthA, [0, 1]);
    } else if (amountB > 1) {
      amountB = 1;
      amountA = clamp((cross - dotA) / lengthA, [0, 1]);
    }
  } else if (lengthA > 1e-12) {
    amountA = clamp(-dotA / lengthA, [0, 1]);
  } else if (lengthB > 1e-12) {
    amountB = clamp(dotB / lengthB, [0, 1]);
  }

  const closestA = startA.clone().addScaledVector(directionA, amountA);
  const closestB = startB.clone().addScaledVector(directionB, amountB);
  return closestA.distanceTo(closestB);
}

function isInsideBody(point, center, radii, clearance) {
  const [radiusX, radiusY, radiusZ] = radii.map((radius) => radius + clearance);
  return (
    (((point.x - center.x) ** 2) / (radiusX ** 2))
    + (((point.y - center.y) ** 2) / (radiusY ** 2))
    + (((point.z - center.z) ** 2) / (radiusZ ** 2))
    < 1
  );
}

function getArmSegments(side, arm) {
  const angles = {};
  ARM_JOINTS.forEach((suffix, index) => {
    angles[getArmJointName(side, suffix)] = arm[index] || 0;
  });
  angles[getArmJointName(side, 'wrist_roll_joint')] = arm[4] || 0;
  const points = getArmLinkPoints(side, angles);
  return points.slice(1).map((end, index) => ({
    start: points[index],
    end,
    radius: index === points.length - 2 ? 0.035 : 0.03,
    joint_index: (side === 'left' ? 0 : 5) + Math.min(index + 1, 4),
  }));
}

function findArmBodyCollisionJointIndex(segments) {
  const bodyParts = [
    { center: new THREE.Vector3(0, 0, 0.25), radii: [0.16, 0.10, 0.26] },
    { center: new THREE.Vector3(0.005, 0, 0.55), radii: [0.12, 0.12, 0.12] },
    { center: new THREE.Vector3(0, 0, -0.08), radii: [0.15, 0.13, 0.12] },
  ];
  let distanceFromShoulder = 0;

  for (const segment of segments) {
    const length = segment.start.distanceTo(segment.end);
    const samples = Math.max(1, Math.ceil(length / 0.02));
    for (let sample = 0; sample <= samples; sample += 1) {
      const distance = length * sample / samples;
      if (distanceFromShoulder + distance < 0.10) continue;
      const point = segment.start.clone().lerp(segment.end, sample / samples);
      if (bodyParts.some(({ center, radii }) => isInsideBody(
        point,
        center,
        radii,
        segment.radius,
      ))) return segment.joint_index;
    }
    distanceFromShoulder += length;
  }
  return null;
}

function findArmSelfCollisionJointIndexes(segments) {
  for (let first = 0; first < segments.length; first += 1) {
    for (let second = first + 3; second < segments.length; second += 1) {
      const a = segments[first];
      const b = segments[second];
      if (segmentDistance(a.start, a.end, b.start, b.end) <= a.radius + b.radius) {
        return [a.joint_index, b.joint_index];
      }
    }
  }
  return [];
}

export function getG1ArmTargetCollisionJointIndexes(target) {
  if (!Array.isArray(target) || target.length !== 10 || target.some((value) => !Number.isFinite(value))) {
    return [];
  }

  const collisionJoints = new Set();
  const arms = {};
  for (const side of ['left', 'right']) {
    const offset = side === 'left' ? 0 : 5;
    const arm = target.slice(offset, offset + 5);
    const [minimumElbow, maximumElbow] = G1_ARM_ELBOW_CLEARANCE_RANGE_RAD;
    if (arm[3] < minimumElbow || arm[3] > maximumElbow) collisionJoints.add(offset + 3);
    arms[side] = getArmSegments(side, arm);
    const bodyCollisionJoint = findArmBodyCollisionJointIndex(arms[side]);
    if (bodyCollisionJoint !== null) collisionJoints.add(bodyCollisionJoint);
    for (const jointIndex of findArmSelfCollisionJointIndexes(arms[side])) {
      collisionJoints.add(jointIndex);
    }
  }

  for (const left of arms.left) {
    for (const right of arms.right) {
      if (segmentDistance(left.start, left.end, right.start, right.end)
          <= left.radius + right.radius) {
        collisionJoints.add(left.joint_index);
        collisionJoints.add(right.joint_index);
      }
    }
  }
  return [...collisionJoints].sort((a, b) => a - b);
}

export function isG1ArmTargetCollisionFree(target) {
  if (!Array.isArray(target) || target.length !== 10 || target.some((value) => !Number.isFinite(value))) {
    return false;
  }
  return getG1ArmTargetCollisionJointIndexes(target).length === 0;
}

export function getG1ArmTransitionCollisionJointIndexes(from, to) {
  if (!Array.isArray(from) || from.length !== 10
      || !Array.isArray(to) || to.length !== 10
      || from.some((value) => !Number.isFinite(value))
      || to.some((value) => !Number.isFinite(value))) return [];
  const steps = Math.max(1, Math.ceil(Math.max(...from.map(
    (value, index) => Math.abs(to[index] - value),
  )) / 0.06));
  for (let step = 0; step <= steps; step += 1) {
    const amount = step / steps;
    const target = from.map((value, index) => value + (to[index] - value) * amount);
    const collisionJoints = getG1ArmTargetCollisionJointIndexes(target);
    if (collisionJoints.length) return collisionJoints;
  }
  return [];
}

export function isG1ArmTransitionCollisionFree(from, to) {
  if (!Array.isArray(from) || from.length !== 10
      || !Array.isArray(to) || to.length !== 10
      || from.some((value) => !Number.isFinite(value))
      || to.some((value) => !Number.isFinite(value))) return false;
  return getG1ArmTransitionCollisionJointIndexes(from, to).length === 0;
}
