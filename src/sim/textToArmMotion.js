import { G1_ARM_JOINT_LIMITS, G1_WAIST_YAW_LIMITS } from './g1ArmJointLimits.js';

const ARM_JOINTS = Object.freeze([
  ['left shoulder pitch', 0],
  ['left shoulder roll', 1],
  ['left shoulder yaw', 2],
  ['left elbow', 3],
  ['left wrist roll', 4],
  ['right shoulder pitch', 5],
  ['right shoulder roll', 6],
  ['right shoulder yaw', 7],
  ['right elbow', 8],
  ['right wrist roll', 9],
]);

const ASSIGNMENT = /(?:(?:set|move)\s+)?(left|right)\s+(shoulder pitch|shoulder roll|shoulder yaw|elbow|wrist roll)\s+(?:to|at|=)\s*(-?\d+(?:\.\d+)?)\s*(degrees?|deg|°|radians?|rad)?|(?:(?:set|move)\s+)?(waist yaw)\s+(?:to|at|=)\s*(-?\d+(?:\.\d+)?)\s*(degrees?|deg|°|radians?|rad)?/gi;

export function parseArmPosePrompt(prompt, baseTarget, baseWaistYawRad = 0) {
  if (typeof prompt !== 'string' || prompt.trim().length < 3 || prompt.length > 500) {
    throw new Error('Describe at least one joint target in a prompt under 500 characters.');
  }
  if (!Array.isArray(baseTarget) || baseTarget.length !== ARM_JOINTS.length
      || baseTarget.some((value) => !Number.isFinite(value))) {
    throw new Error('The starting arm pose is invalid.');
  }

  const targetRad = [...baseTarget];
  let waistYawRad = baseWaistYawRad;
  const assignments = [];
  const assignedJoints = new Set();
  let remaining = prompt;
  for (const match of prompt.matchAll(ASSIGNMENT)) {
    const side = match[1]?.toLowerCase();
    const joint = match[2]?.toLowerCase();
    const rawValue = match[3] ?? match[6];
    const unit = (match[4] ?? match[7] ?? 'degrees').toLowerCase();
    const label = match[5] ? 'waist yaw' : `${side} ${joint}`;
    const index = match[5]
      ? 10
      : ARM_JOINTS.find(([name]) => name === label)?.[1];
    if (index === undefined) continue;
    if (assignedJoints.has(index)) {
      throw new Error(`The prompt sets ${label} more than once.`);
    }
    assignedJoints.add(index);
    const numericValue = Number(rawValue);
    const radians = unit.startsWith('rad')
      ? numericValue
      : numericValue * Math.PI / 180;
    if (!Number.isFinite(radians)) {
      throw new Error(`${label} must use a finite angle.`);
    }
    const [minimum, maximum] = index === 10
      ? G1_WAIST_YAW_LIMITS
      : G1_ARM_JOINT_LIMITS[index];
    if (radians < minimum || radians > maximum) {
      throw new Error(`${label} must be between ${minimum.toFixed(2)} and ${maximum.toFixed(2)} radians.`);
    }
    if (index === 10) waistYawRad = radians;
    else targetRad[index] = radians;
    assignments.push({ joint: label, radians });
    remaining = remaining.replace(match[0], ' ');
  }

  if (!assignments.length) {
    throw new Error('Use explicit targets such as “left elbow to 45 degrees”.');
  }
  const unsupported = remaining
    .replace(/\b(?:and|then|please|set|move)\b/gi, '')
    .replace(/[,.!?;°]/g, '')
    .replace(/\s/g, '');
  if (unsupported) {
    throw new Error('Use explicit joint targets only, for example “left shoulder pitch to 25 degrees”.');
  }
  return { target_rad: targetRad, waist_yaw_rad: waistYawRad, assignments };
}
