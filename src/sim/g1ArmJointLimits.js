export const G1_ARM_JOINT_LIMITS = Object.freeze([
  Object.freeze([-3.0892, 2.6704]),
  Object.freeze([-1.5882, 2.2515]),
  Object.freeze([-2.618, 2.618]),
  Object.freeze([-1.0472, 2.0944]),
  Object.freeze([-1.972222054, 1.972222054]),
  Object.freeze([-3.0892, 2.6704]),
  Object.freeze([-2.2515, 1.5882]),
  Object.freeze([-2.618, 2.618]),
  Object.freeze([-1.0472, 2.0944]),
  Object.freeze([-1.972222054, 1.972222054]),
]);

export const G1_WAIST_YAW_LIMITS = Object.freeze([-2.618, 2.618]);
export const G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND = 30;

export function clampG1ArmJointPosition(jointIndex, position) {
  const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex] || [];
  if (!Number.isFinite(position) || !Number.isFinite(minimum) || !Number.isFinite(maximum)) {
    return position;
  }
  return Math.min(maximum, Math.max(minimum, position));
}

export function roundG1ArmJointPosition(jointIndex, position) {
  const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex] || [];
  if (!Number.isFinite(position) || !Number.isFinite(minimum) || !Number.isFinite(maximum)) {
    return position;
  }
  const rounded = Math.round((position + Math.sign(position) * Number.EPSILON) * 100) / 100;
  const minimumAtHundredth = Math.ceil(minimum * 100) / 100;
  const maximumAtHundredth = Math.floor(maximum * 100) / 100;
  return Math.min(maximumAtHundredth, Math.max(minimumAtHundredth, rounded));
}

export function normalizeG1ArmTarget(target) {
  if (!Array.isArray(target) || target.length !== G1_ARM_JOINT_LIMITS.length) {
    throw new Error(`Arm target must contain exactly ${G1_ARM_JOINT_LIMITS.length} joint positions.`);
  }
  return target.map((position, jointIndex) => {
    if (!Number.isFinite(position)) {
      throw new Error(`Arm target joint ${jointIndex + 1} must be finite.`);
    }
    return clampG1ArmJointPosition(jointIndex, position);
  });
}

export function applyG1ArmJointDelta(target, jointIndex, delta) {
  if (!Array.isArray(target) || target.length !== G1_ARM_JOINT_LIMITS.length) {
    throw new Error('Arm target must contain exactly ten joint positions.');
  }
  const normalized = normalizeG1ArmTarget(target);
  if (!G1_ARM_JOINT_LIMITS[jointIndex] || !Number.isFinite(delta)) {
    return normalized;
  }
  normalized[jointIndex] = clampG1ArmJointPosition(jointIndex, normalized[jointIndex] + delta);
  return normalized;
}
