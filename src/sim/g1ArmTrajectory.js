import { G1_ARM_JOINT_LIMITS } from './g1ArmJointLimits.js';

export const ARM_TRAJECTORY_SCHEMA_VERSION = 1;
export const ARM_SDK_TARGET_RATE_HZ = 50;
export const ARM_MAX_JOINT_SPEED_RAD_PER_SECOND = 0.5;
export const ARM_PREVIEW_SAMPLE_RATES_HZ = Object.freeze([5, 10, 15, 20, 30, 60]);
export const ARM_MAX_KEYFRAMES = 128;

export const G1_ARM_JOINT_NAMES = Object.freeze([
  'left_shoulder_pitch_joint',
  'left_shoulder_roll_joint',
  'left_shoulder_yaw_joint',
  'left_elbow_joint',
  'left_wrist_roll_joint',
  'right_shoulder_pitch_joint',
  'right_shoulder_roll_joint',
  'right_shoulder_yaw_joint',
  'right_elbow_joint',
  'right_wrist_roll_joint',
]);

export const DEFAULT_ARM_POSE_RAD = Object.freeze([
  0.35, 0.18, 0, 0.87, 0,
  0.35, -0.18, 0, 0.87, 0,
]);

function isValidTarget(target) {
  return Array.isArray(target)
    && target.length === G1_ARM_JOINT_NAMES.length
    && target.every((position, index) => {
      const [minimum, maximum] = G1_ARM_JOINT_LIMITS[index];
      return Number.isFinite(position) && position >= minimum && position <= maximum;
    });
}

export function minimumArmTransitionSeconds(from, to) {
  if (!isValidTarget(from) || !isValidTarget(to)) {
    throw new Error('Both arm poses must contain ten joint angles within the G1 limits.');
  }
  const maximumJointDelta = Math.max(...from.map((position, index) => (
    Math.abs(to[index] - position)
  )));
  return maximumJointDelta / ARM_MAX_JOINT_SPEED_RAD_PER_SECOND;
}

export function createArmMotionWorkspace(
  name = 'Untitled arm motion',
  {
    targets = null,
    holdSecondsByTarget = [],
    catalogSource = null,
  } = {},
) {
  const initialTargets = targets ?? [DEFAULT_ARM_POSE_RAD];
  if (!Array.isArray(initialTargets) || !initialTargets.length || initialTargets.length > ARM_MAX_KEYFRAMES) {
    throw new Error(`Arm motion must contain between one and ${ARM_MAX_KEYFRAMES} targets.`);
  }
  let previousTarget = DEFAULT_ARM_POSE_RAD;
  const keyframes = initialTargets.map((target, index) => {
    if (!isValidTarget(target)) {
      throw new Error(`Arm target ${index + 1} has invalid joint values.`);
    }
    const transitionSeconds = targets === null && index === 0
      ? 0
      : Math.max(0.5, minimumArmTransitionSeconds(previousTarget, target));
    previousTarget = target;
    return {
      id: `keyframe-${globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${index}`}`,
      target_rad: [...target],
      transition_seconds: transitionSeconds,
      hold_seconds: holdSecondsByTarget[index] ?? 1,
    };
  });
  return {
    schema_version: ARM_TRAJECTORY_SCHEMA_VERSION,
    id: `arm-motion-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
    name,
    ...(catalogSource ? { catalog_source: { ...catalogSource } } : {}),
    keyframes,
    preview_sample_hz: 15,
    ending: {
      behavior: 'release_in_final',
    },
    lifecycle: {
      test_status: 'untested',
      test_evidence: null,
      approved: false,
      published_command: null,
    },
    editor: {
      selected_keyframe_id: null,
      playback_time_seconds: 0,
      is_playing: false,
    },
  };
}

export function normalizeArmMotionWorkspace(workspace) {
  const keyframes = workspace.keyframes.map((frame) => ({ ...frame }));
  const legacyReturnSeconds = workspace.ending?.behavior === 'return_to_start'
    ? Number(workspace.ending.return_seconds) || 0
    : 0;
  if (legacyReturnSeconds > 0 && keyframes.length) {
    const lastIndex = keyframes.length - 1;
    keyframes[lastIndex] = {
      ...keyframes[lastIndex],
      hold_seconds: Math.max(keyframes[lastIndex].hold_seconds || 0, legacyReturnSeconds),
    };
  }
  return {
    ...workspace,
    keyframes,
    ending: { behavior: 'release_in_final' },
  };
}

export function validateArmMotionWorkspace(workspace) {
  if (!workspace || workspace.schema_version !== ARM_TRAJECTORY_SCHEMA_VERSION) {
    throw new Error('Arm motion workspace version is unsupported.');
  }
  if (typeof workspace.id !== 'string' || !workspace.id || typeof workspace.name !== 'string') {
    throw new Error('Arm motion workspace requires an ID and name.');
  }
  if (!Array.isArray(workspace.keyframes) || workspace.keyframes.length < 1
      || workspace.keyframes.length > ARM_MAX_KEYFRAMES) {
    throw new Error(`Arm motion must contain between one and ${ARM_MAX_KEYFRAMES} keyframes.`);
  }
  let previousTarget = DEFAULT_ARM_POSE_RAD;
  for (const [index, frame] of workspace.keyframes.entries()) {
    if (typeof frame.id !== 'string' || !frame.id || !isValidTarget(frame.target_rad)) {
      throw new Error(`Keyframe ${index + 1} has invalid joint values.`);
    }
    if (!Number.isFinite(frame.hold_seconds) || frame.hold_seconds < 0 || frame.hold_seconds > 3600) {
      throw new Error(`Keyframe ${index + 1} hold must be between 0 and 3600 seconds.`);
    }
    if (!Number.isFinite(frame.transition_seconds) || frame.transition_seconds < 0 || frame.transition_seconds > 3600) {
      throw new Error(`Keyframe ${index + 1} transition must be between 0 and 3600 seconds.`);
    }
    const minimum = minimumArmTransitionSeconds(previousTarget, frame.target_rad);
    if (frame.transition_seconds + 1e-9 < minimum) {
      throw new Error(`Keyframe ${index + 1} transition is too short; minimum is ${minimum.toFixed(2)} seconds.`);
    }
    previousTarget = frame.target_rad;
  }
  if (!ARM_PREVIEW_SAMPLE_RATES_HZ.includes(workspace.preview_sample_hz)) {
    throw new Error('Arm preview sample density is unsupported.');
  }
  if (workspace.ending?.behavior !== 'release_in_final') {
    throw new Error('Arm motion ending behavior is unsupported.');
  }
  return workspace;
}

export function buildArmMotionFrames(workspace) {
  validateArmMotionWorkspace(workspace);
  const frames = [];
  let time = 0;
  let previousTarget = [...DEFAULT_ARM_POSE_RAD];
  const samplesPerSecond = workspace.preview_sample_hz;

  const appendTransition = (target, duration, keyframeId, kind) => {
    const steps = Math.max(1, Math.ceil(duration * samplesPerSecond));
    for (let step = 1; step <= steps; step += 1) {
      const amount = step / steps;
      frames.push({
        time: Number((time + (duration * amount)).toFixed(4)),
        joints_rad: previousTarget.map((position, index) => (
          position + (target[index] - position) * amount
        )),
        keyframe_id: keyframeId,
        kind,
        editable: step === steps,
      });
    }
    time += duration;
    previousTarget = [...target];
  };

  workspace.keyframes.forEach((keyframe, index) => {
    if (keyframe.transition_seconds > 0) {
      appendTransition(keyframe.target_rad, keyframe.transition_seconds, keyframe.id, 'transition');
    } else if (index === 0) {
      frames.push({
        time,
        joints_rad: [...keyframe.target_rad],
        keyframe_id: keyframe.id,
        kind: 'keyframe',
        editable: true,
      });
      previousTarget = [...keyframe.target_rad];
    }
    if (keyframe.hold_seconds > 0) {
      frames.push({
        time: Number((time + keyframe.hold_seconds).toFixed(4)),
        joints_rad: [...keyframe.target_rad],
        keyframe_id: keyframe.id,
        kind: 'hold',
        editable: false,
      });
    }
    time += keyframe.hold_seconds;
  });

  return frames;
}

export function promoteArmMotionFrame(workspace, frame) {
  if (!frame || !Array.isArray(frame.joints_rad) || !isValidTarget(frame.joints_rad)) {
    throw new Error('Only a valid generated arm frame can be promoted to a keyframe.');
  }
  if (workspace.keyframes.length >= ARM_MAX_KEYFRAMES) {
    throw new Error(`Arm motion cannot exceed ${ARM_MAX_KEYFRAMES} keyframes.`);
  }
  const index = workspace.keyframes.findIndex(({ id }) => id === frame.keyframe_id);
  const insertAt = index < 0 ? workspace.keyframes.length : index + 1;
  const previous = workspace.keyframes[Math.max(0, insertAt - 1)];
  const keyframe = {
    id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
    target_rad: [...frame.joints_rad],
    transition_seconds: Math.max(
      minimumArmTransitionSeconds(previous.target_rad, frame.joints_rad),
      0.02,
    ),
    hold_seconds: 1,
  };
  const next = {
    ...workspace,
    keyframes: [
      ...workspace.keyframes.slice(0, insertAt),
      keyframe,
      ...workspace.keyframes.slice(insertAt),
    ],
    lifecycle: { test_status: 'untested', test_evidence: null, approved: false, published_command: null },
    editor: { ...workspace.editor, selected_keyframe_id: keyframe.id, is_playing: false },
  };
  if (insertAt + 1 < next.keyframes.length) {
    const following = next.keyframes[insertAt + 1];
    const minFollowing = minimumArmTransitionSeconds(keyframe.target_rad, following.target_rad);
    next.keyframes[insertAt + 1] = {
      ...following,
      transition_seconds: Math.max(following.transition_seconds, minFollowing),
    };
  }
  return next;
}

export function createRobotTrajectoryTargets(workspace) {
  validateArmMotionWorkspace(workspace);
  const targets = [];
  let previousTarget = [...DEFAULT_ARM_POSE_RAD];
  for (const keyframe of workspace.keyframes) {
    const minimum = minimumArmTransitionSeconds(previousTarget, keyframe.target_rad);
    if (keyframe.transition_seconds + 1e-9 < minimum) {
      throw new Error(`Keyframe ${keyframe.id} transition is below the safe minimum.`);
    }
    targets.push({
      target_rad: [...keyframe.target_rad],
      transition_seconds: keyframe.transition_seconds,
      hold_seconds: keyframe.hold_seconds,
      keyframe_id: keyframe.id,
    });
    previousTarget = keyframe.target_rad;
  }
  return {
    target_rate_hz: ARM_SDK_TARGET_RATE_HZ,
    ending_behavior: workspace.ending.behavior,
    targets,
  };
}
