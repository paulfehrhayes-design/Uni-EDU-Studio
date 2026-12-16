import * as THREE from 'three';
import { G1_MODEL_INFO } from './g1ModelRuntime.js';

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
    const angle = joint.name === 'waist_yaw_joint'
      ? angles.waist_yaw_joint || 0
      : angles[getArmJointName(side, joint.name.slice(side.length + 1))] || 0;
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

export function getG1ArmHandPosition(side, target, waistYawRad = 0) {
  const angles = {};
  ARM_JOINTS.forEach((suffix, index) => {
    angles[getArmJointName(side, suffix)] = target[index] || 0;
  });
  angles[getArmJointName(side, 'wrist_roll_joint')] = target[4] || 0;
  angles.waist_yaw_joint = waistYawRad;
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

const ARM_COLLISION_CAPSULES = [
  {
    jointSuffix: 'shoulder_pitch_joint',
    from: [0, 0, 0],
    to: [0, 0.038, -0.013831],
    jointOffset: 0,
    kind: 'shoulder-connector',
  },
  {
    jointSuffix: 'shoulder_roll_joint',
    from: [0, 0, 0],
    to: [0, 0, -0.1032],
    jointOffset: 1,
    kind: 'upper-arm',
  },
  {
    jointSuffix: 'shoulder_yaw_joint',
    from: [0, 0, -0.08],
    to: [0, 0, 0.05],
    jointOffset: 2,
    kind: 'upper-arm',
  },
  {
    jointSuffix: 'elbow_joint',
    from: [-0.01, 0, -0.01],
    to: [0.08, 0, -0.01],
    jointOffset: 3,
    kind: 'forearm',
  },
  {
    jointSuffix: 'wrist_roll_joint',
    from: [0.02, 0, 0],
    to: [0.22, 0, 0],
    jointOffset: 4,
    kind: 'hand',
  },
];

const BODY_COLLISION_CAPSULES = [
  {
    part: 'torso',
    start: new THREE.Vector3(0.0060365, 0, 0.124),
    end: new THREE.Vector3(0.0060365, 0, 0.244),
    radius: 0.09,
    rotatesWithWaist: true,
  },
  {
    part: 'head',
    start: new THREE.Vector3(-0.0039635, 0, 0.474),
    end: new THREE.Vector3(-0.0039635, 0, 0.474),
    radius: 0.06,
    rotatesWithWaist: true,
  },
  {
    part: 'pelvis',
    start: new THREE.Vector3(0, 0, -0.08),
    end: new THREE.Vector3(0, 0, -0.08),
    radius: 0.07,
    rotatesWithWaist: false,
  },
  ...['left', 'right'].flatMap((side) => {
    const bodyShapes = [
      {
        link: `${side}_hip_roll_link`,
        part: `${side} hip`,
        from: [0.02, 0, 0],
        to: [0.02, 0, -0.08],
        radius: 0.06,
      },
      {
        link: `${side}_hip_yaw_link`,
        part: `${side} hip`,
        from: [0, 0, -0.03],
        to: [-0.06, 0, -0.17],
        radius: 0.055,
      },
      {
        link: `${side}_knee_link`,
        part: `${side} thigh`,
        from: [0.01, 0, 0],
        to: [0.01, 0, -0.15],
        radius: 0.045,
      },
      {
        link: `${side}_knee_link`,
        part: `${side} shin`,
        from: [0.01, 0, -0.2],
        to: [0.01, 0, -0.28],
        radius: 0.03,
      },
      ...[
        [[0.1, -0.026, -0.025], [0.05, -0.026, -0.025]],
        [[-0.044, -0.018, -0.025], [0.123, -0.018, -0.025]],
        [[-0.052, -0.01, -0.025], [0.13, -0.01, -0.025]],
        [[-0.054, 0, -0.025], [0.132, 0, -0.025]],
        [[-0.052, 0.01, -0.025], [0.13, 0.01, -0.025]],
        [[-0.044, 0.018, -0.025], [0.123, 0.018, -0.025]],
        [[0.1, 0.026, -0.025], [0.05, 0.026, -0.025]],
      ].map(([from, to]) => ({
        link: `${side}_ankle_roll_link`,
        part: `${side} foot`,
        from,
        to,
        radius: 0.01,
      })),
    ];
    return bodyShapes.map(({ link, part, from, to, radius }) => {
      const chain = [];
      let currentLink = link;
      while (currentLink !== 'pelvis') {
        const joint = JOINTS_BY_CHILD.get(currentLink);
        if (!joint) throw new Error(`G1 collision model has no parent joint for ${currentLink}.`);
        chain.push(joint);
        currentLink = joint.parent;
      }
      const transform = new THREE.Matrix4();
      chain.reverse().forEach((joint) => transform.multiply(getOriginTransform(joint)));
      return {
        start: new THREE.Vector3(...from).applyMatrix4(transform),
        end: new THREE.Vector3(...to).applyMatrix4(transform),
        radius,
        part,
        rotatesWithWaist: false,
      };
    });
  }),
];
const WAIST_YAW_PIVOT = new THREE.Vector3(-0.0039635, 0, 0.044);

function getArmCollisionSegments(side, arm, waistYawRad) {
  const angles = {};
  ARM_JOINTS.forEach((suffix, index) => {
    angles[getArmJointName(side, suffix)] = arm[index] || 0;
  });
  angles[getArmJointName(side, 'wrist_roll_joint')] = arm[4] || 0;
  angles.waist_yaw_joint = waistYawRad;
  const segments = [];
  const transform = new THREE.Matrix4();
  for (const joint of ARM_CHAINS[side]) {
    transform.multiply(getOriginTransform(joint));
    if (joint.type !== 'revolute') continue;
    const [x, y, z] = joint.axis.split(/\s+/).map(Number);
    const angle = joint.name === 'waist_yaw_joint'
      ? angles.waist_yaw_joint || 0
      : angles[getArmJointName(side, joint.name.slice(side.length + 1))] || 0;
    transform.multiply(new THREE.Matrix4().makeRotationFromQuaternion(
      new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(x, y, z).normalize(), angle),
    ));
    const geometry = ARM_COLLISION_CAPSULES.find(
      ({ jointSuffix }) => joint.name === getArmJointName(side, jointSuffix),
    );
    if (!geometry) continue;
    const handEnd = geometry.kind === 'hand'
      ? [0.22, side === 'left' ? -0.02 : 0.02, 0]
      : geometry.jointSuffix === 'shoulder_pitch_joint'
        ? [0, side === 'left' ? 0.038 : -0.038, -0.013831]
      : geometry.to;
    segments.push({
      start: new THREE.Vector3(...geometry.from).applyMatrix4(transform),
      end: new THREE.Vector3(...handEnd).applyMatrix4(transform),
      radius: 0.035,
      joint_index: (side === 'left' ? 0 : 5) + geometry.jointOffset,
      side,
      kind: geometry.kind,
    });
  }
  return segments;
}

function getArmPartName(segment) {
  const label = segment.kind.replaceAll('-', ' ');
  return `${segment.side} ${label}`;
}

function getTargetCollisionDetailsAtPose(target, waistYawRad) {
  const arms = {};
  const details = [];
  for (const side of ['left', 'right']) {
    const offset = side === 'left' ? 0 : 5;
    arms[side] = getArmCollisionSegments(side, target.slice(offset, offset + 5), waistYawRad);
    for (const segment of arms[side]) {
      for (const body of BODY_COLLISION_CAPSULES) {
        if (segment.kind === 'shoulder-connector' && body.part === 'torso') continue;
        const start = body.start.clone();
        const end = body.end.clone();
        if (body.rotatesWithWaist) {
          start.sub(WAIST_YAW_PIVOT).applyAxisAngle(
            new THREE.Vector3(0, 0, 1),
            waistYawRad,
          ).add(WAIST_YAW_PIVOT);
          end.sub(WAIST_YAW_PIVOT).applyAxisAngle(
            new THREE.Vector3(0, 0, 1),
            waistYawRad,
          ).add(WAIST_YAW_PIVOT);
        }
        if (segmentDistance(segment.start, segment.end, start, end)
            <= segment.radius + body.radius) {
          details.push({
            type: 'arm-body',
            parts: [getArmPartName(segment), body.part],
            joint_indexes: [segment.joint_index],
          });
        }
      }
    }

    for (let first = 0; first < arms[side].length; first += 1) {
      for (let second = first + 1; second < arms[side].length; second += 1) {
        const a = arms[side][first];
        const b = arms[side][second];
        const aIsUpperArm = a.kind === 'upper-arm' || a.kind === 'shoulder-connector';
        const bIsUpperArm = b.kind === 'upper-arm' || b.kind === 'shoulder-connector';
        if (second === first + 1 || (aIsUpperArm && bIsUpperArm)) continue;
        if (segmentDistance(a.start, a.end, b.start, b.end) <= a.radius + b.radius) {
          details.push({
            type: 'arm-self',
            parts: [getArmPartName(a), getArmPartName(b)],
            joint_indexes: [a.joint_index, b.joint_index],
          });
        }
      }
    }
  }

  for (const left of arms.left) {
    for (const right of arms.right) {
      // The robot's rubber hands may intentionally touch in actions such as clapping.
      if (left.kind === 'hand' && right.kind === 'hand') continue;
      if (segmentDistance(left.start, left.end, right.start, right.end)
          <= left.radius + right.radius) {
        details.push({
          type: 'arm-arm',
          parts: [getArmPartName(left), getArmPartName(right)],
          joint_indexes: [left.joint_index, right.joint_index],
        });
      }
    }
  }
  return details;
}

export function getG1ArmTargetCollisionDetails(target, waistYawRad = 0) {
  if (!Array.isArray(target) || target.length !== 10
      || target.some((value) => !Number.isFinite(value))
      || !Number.isFinite(waistYawRad)) return [];
  const details = getTargetCollisionDetailsAtPose(target, waistYawRad);
  if (
    details.length
    && Math.abs(waistYawRad) > 1e-9
    && getTargetCollisionDetailsAtPose(target, 0).length === 0
  ) {
    details.push({
      type: 'waist-yaw-clearance',
      parts: ['waist yaw'],
      joint_indexes: [10],
    });
  }
  return details;
}

export function getG1ArmTransitionCollisionDetails(
  from,
  to,
  fromWaistYawRad = 0,
  toWaistYawRad = 0,
) {
  if (!Array.isArray(from) || from.length !== 10
      || !Array.isArray(to) || to.length !== 10
      || from.some((value) => !Number.isFinite(value))
      || to.some((value) => !Number.isFinite(value))
      || !Number.isFinite(fromWaistYawRad)
      || !Number.isFinite(toWaistYawRad)) return [];
  const steps = Math.max(1, Math.ceil(Math.max(
    ...from.map((value, index) => Math.abs(to[index] - value)),
    Math.abs(toWaistYawRad - fromWaistYawRad),
  ) / 0.06));
  for (let step = 0; step <= steps; step += 1) {
    const progress = step / steps;
    const target = from.map((value, index) => value + (to[index] - value) * progress);
    const waistYawRad = fromWaistYawRad + (toWaistYawRad - fromWaistYawRad) * progress;
    const details = getG1ArmTargetCollisionDetails(target, waistYawRad);
    if (details.length) return details.map((detail) => ({ ...detail, progress }));
  }
  return [];
}

function findArmBodyCollisionJointIndex(segments, waistYawRad) {
  for (const segment of segments) {
    const collision = BODY_COLLISION_CAPSULES.some((body, bodyIndex) => {
      if (segment.kind === 'shoulder-connector' && bodyIndex === 0) return false;
      const start = body.start.clone();
      const end = body.end.clone();
      if (body.rotatesWithWaist) {
        start.sub(WAIST_YAW_PIVOT).applyAxisAngle(
          new THREE.Vector3(0, 0, 1),
          waistYawRad,
        ).add(WAIST_YAW_PIVOT);
        end.sub(WAIST_YAW_PIVOT).applyAxisAngle(
          new THREE.Vector3(0, 0, 1),
          waistYawRad,
        ).add(WAIST_YAW_PIVOT);
      }
      return segmentDistance(segment.start, segment.end, start, end)
        <= segment.radius + body.radius;
    });
    if (collision) return segment.joint_index;
  }
  return null;
}

function findArmSelfCollisionJointIndexes(segments) {
  for (let first = 0; first < segments.length; first += 1) {
    for (let second = first + 1; second < segments.length; second += 1) {
      const a = segments[first];
      const b = segments[second];
      const aIsUpperArm = a.kind === 'upper-arm' || a.kind === 'shoulder-connector';
      const bIsUpperArm = b.kind === 'upper-arm' || b.kind === 'shoulder-connector';
      if (second === first + 1 || (aIsUpperArm && bIsUpperArm)) continue;
      if (segmentDistance(a.start, a.end, b.start, b.end) <= a.radius + b.radius) {
        return [a.joint_index, b.joint_index];
      }
    }
  }
  return [];
}

export function getG1ArmTargetCollisionJointIndexes(target, waistYawRad = 0) {
  if (!Array.isArray(target) || target.length !== 10 || target.some((value) => !Number.isFinite(value))) {
    return [];
  }
  if (!Number.isFinite(waistYawRad)) return [];

  const collisionJoints = new Set();
  const arms = {};
  for (const side of ['left', 'right']) {
    const offset = side === 'left' ? 0 : 5;
    const arm = target.slice(offset, offset + 5);
    arms[side] = getArmCollisionSegments(side, arm, waistYawRad);
    const bodyCollisionJoint = findArmBodyCollisionJointIndex(arms[side], waistYawRad);
    if (bodyCollisionJoint !== null) collisionJoints.add(bodyCollisionJoint);
    for (const jointIndex of findArmSelfCollisionJointIndexes(arms[side])) {
      collisionJoints.add(jointIndex);
    }
  }

  for (const left of arms.left) {
    for (const right of arms.right) {
      if (left.kind === 'hand' && right.kind === 'hand') continue;
      if (segmentDistance(left.start, left.end, right.start, right.end)
          <= left.radius + right.radius) {
        collisionJoints.add(left.joint_index);
        collisionJoints.add(right.joint_index);
      }
    }
  }
  if (
    collisionJoints.size
    && Math.abs(waistYawRad) > 1e-9
    && getG1ArmTargetCollisionJointIndexes(target, 0).length === 0
  ) collisionJoints.add(10);
  return [...collisionJoints].sort((a, b) => a - b);
}

export function isG1ArmTargetCollisionFree(target, waistYawRad = 0) {
  if (!Array.isArray(target) || target.length !== 10 || target.some((value) => !Number.isFinite(value))) {
    return false;
  }
  return getG1ArmTargetCollisionJointIndexes(target, waistYawRad).length === 0;
}

export function getG1ArmTransitionCollisionJointIndexes(from, to, fromWaistYawRad = 0, toWaistYawRad = 0) {
  if (!Array.isArray(from) || from.length !== 10
      || !Array.isArray(to) || to.length !== 10
      || from.some((value) => !Number.isFinite(value))
      || to.some((value) => !Number.isFinite(value))
      || !Number.isFinite(fromWaistYawRad)
      || !Number.isFinite(toWaistYawRad)) return [];
  const steps = Math.max(1, Math.ceil(Math.max(
    ...from.map((value, index) => Math.abs(to[index] - value)),
    Math.abs(toWaistYawRad - fromWaistYawRad),
  ) / 0.06));
  for (let step = 0; step <= steps; step += 1) {
    const amount = step / steps;
    const target = from.map((value, index) => value + (to[index] - value) * amount);
    const waistYawRad = fromWaistYawRad + (toWaistYawRad - fromWaistYawRad) * amount;
    const collisionJoints = getG1ArmTargetCollisionJointIndexes(target, waistYawRad);
    if (collisionJoints.length) return collisionJoints;
  }
  return [];
}

export function isG1ArmTransitionCollisionFree(from, to, fromWaistYawRad = 0, toWaistYawRad = 0) {
  if (!Array.isArray(from) || from.length !== 10
      || !Array.isArray(to) || to.length !== 10
      || from.some((value) => !Number.isFinite(value))
      || to.some((value) => !Number.isFinite(value))) return false;
  return getG1ArmTransitionCollisionJointIndexes(
    from,
    to,
    fromWaistYawRad,
    toWaistYawRad,
  ).length === 0;
}
