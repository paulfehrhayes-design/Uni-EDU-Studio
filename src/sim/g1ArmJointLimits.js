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

export function clampG1ArmJointPosition(jointIndex, position) {
  const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex] || [];
  if (!Number.isFinite(position) || !Number.isFinite(minimum) || !Number.isFinite(maximum)) {
    return position;
  }
  return Math.min(maximum, Math.max(minimum, position));
}
