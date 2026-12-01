import { getDuetArmCatalog, getDuetArmPoseNames, getDuetArmPoseTarget } from './duetArmCatalog.js';
import { DUET_COMMANDS } from './duetCommands.js';
import { G1_ARM_JOINT_LIMITS } from './g1ArmJointLimits.js';

const catalog = getDuetArmCatalog();
const carryTarget = getDuetArmPoseTarget('carry');

function assertTargets(targets, catalogId) {
  if (!Array.isArray(targets) || !targets.length || targets.length > 32) {
    throw new Error(`Arm library entry ${catalogId} must contain 1 to 32 targets.`);
  }
  targets.forEach((target, targetIndex) => {
    if (!Array.isArray(target) || target.length !== G1_ARM_JOINT_LIMITS.length) {
      throw new Error(`Arm library entry ${catalogId} target ${targetIndex + 1} must contain ten joints.`);
    }
    target.forEach((value, jointIndex) => {
      const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
      if (!Number.isFinite(value) || value < minimum || value > maximum) {
        throw new Error(`Arm library entry ${catalogId} exceeds the G1 limit for joint ${jointIndex + 1}.`);
      }
    });
  });
}

function entry(catalogId, label, description, targets, holdSecondsByTarget = []) {
  assertTargets(targets, catalogId);
  return Object.freeze({
    catalog_id: catalogId,
    label,
    description,
    targets: Object.freeze(targets.map((target) => Object.freeze([...target]))),
    hold_seconds_by_target: Object.freeze(targets.map((_, index) => (
      Number.isFinite(holdSecondsByTarget[index]) ? holdSecondsByTarget[index] : 1
    ))),
  });
}

export function getLegacyArmMotionCandidates() {
  const poses = getDuetArmPoseNames().map((poseName) => entry(
    `duet:pose:${poseName}`,
    `Pose · ${poseName.replaceAll('_', ' ')}`,
    `Catalog target for ${poseName.replaceAll('_', ' ')}.`,
    [getDuetArmPoseTarget(poseName)],
  ));

  const gestures = Object.entries(catalog.gestures).map(([gestureId, gesture]) => entry(
    `duet:gesture:${gestureId}`,
    `Gesture · ${gesture.label}`,
    `Catalog gesture sequence: ${gesture.poses.join(' → ')}.`,
    gesture.poses.map(getDuetArmPoseTarget),
  ));

  const sequences = DUET_COMMANDS
    .filter((definition) => definition.armPoses?.length && definition.armTargets?.length)
    .map((definition) => entry(
      `duet:sequence:${definition.method}`,
      `Sequence · ${definition.label.replace(/%1.*$/, '').trim()}`,
      definition.description,
      definition.armTargets,
      definition.armTargets.map(() => (
        definition.args.find((argument) => argument.name === 'SECONDS')?.value ?? 1
      )),
    ));

  const poseMacros = getDuetArmPoseNames().flatMap((poseName) => {
    const target = getDuetArmPoseTarget(poseName);
    return [
      entry(
        `duet:macro:hold_pose:${poseName}`,
        `Macro · Hold ${poseName.replaceAll('_', ' ')} then carry`,
        'Bounded Legacy equivalent of the DUET timed-pose macro.',
        [target, carryTarget],
        [3, 0],
      ),
      entry(
        `duet:macro:hold_pose_until_reset:${poseName}`,
        `Macro · Hold ${poseName.replaceAll('_', ' ')} for 20s then carry`,
        'Bounded Legacy test equivalent of the DUET until-reset macro; the catalog hold is limited to 20 seconds before returning to carry.',
        [target, carryTarget],
        [20, 0],
      ),
    ];
  });

  return [...poses, ...gestures, ...sequences, ...poseMacros];
}

export function getLegacyArmMotionCandidate(catalogId) {
  return getLegacyArmMotionCandidates().find((candidate) => candidate.catalog_id === catalogId) || null;
}
