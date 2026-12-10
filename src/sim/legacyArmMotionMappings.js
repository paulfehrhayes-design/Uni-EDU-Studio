import { G1_ARM_HOLD_PRESETS } from './g1Commands.js';
import {
  ARM_CONTROL_PERIOD_SECONDS,
  ARM_MAX_KEYFRAMES,
  ARM_TRAJECTORY_SCHEMA_VERSION,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
} from './g1ArmTrajectory.js';
import {
  G1_ARM_ELBOW_CLEARANCE_RANGE_RAD,
  mirrorG1ArmTargetAcrossBody,
} from './g1ArmKinematics.js';

export const LEGACY_ARM_RECORDING_COLLECTION_FORMAT = 'uni-edu-studio/g1-motion-recordings';

function createId(value) {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 80);
}

function getRecordingAction(recording) {
  const actions = [...String(recording.command || '').matchAll(/robot\.arm_action\("([^"]+)"\)/g)]
    .map((match) => match[1]);
  return actions.length === 1 ? actions[0] : null;
}

function getArmTargets(recording, jointIndexes) {
  const frames = recording.frames;
  if (!Array.isArray(frames) || frames.length < 2 || frames.length > ARM_MAX_KEYFRAMES) {
    throw new Error('Each Legacy recording must contain 2 to 128 samples.');
  }
  let previousTime = -1;
  return frames.map((frame, frameIndex) => {
    if (
      !Number.isFinite(frame?.time_s)
      || frame.time_s < 0
      || frame.time_s <= previousTime
      || !Array.isArray(frame.positions_rad)
      || jointIndexes.some((jointIndex) => !Number.isFinite(frame.positions_rad[jointIndex]))
    ) {
      throw new Error(`Recorded sample ${frameIndex + 1} has invalid time or arm positions.`);
    }
    if (frameIndex === 0 && frame.time_s !== 0) {
      throw new Error('Each Legacy recording must start at time zero.');
    }
    previousTime = frame.time_s;
    return {
      time: frame.time_s,
      target: jointIndexes.map((jointIndex) => frame.positions_rad[jointIndex]),
    };
  });
}

function makeWorkspace(recording, targets, motionType, flipped, sourceIndex) {
  const direction = flipped ? 'flipped' : 'original';
  const name = `${recording.name}${flipped ? ' (Flipped)' : ''}`;
  const keyframeSamples = motionType === 'pose'
    ? [targets.reduce((farthest, sample) => {
      const sampleDelta = Math.max(...sample.target.map(
        (position, index) => Math.abs(position - targets[0].target[index]),
      ));
      const farthestDelta = Math.max(...farthest.target.map(
        (position, index) => Math.abs(position - targets[0].target[index]),
      ));
      return sampleDelta > farthestDelta ? sample : farthest;
    })]
    : targets;
  let adjustedElbowKeyframeCount = 0;
  const keyframes = keyframeSamples.map((sample, index) => {
    const target = flipped ? mirrorG1ArmTargetAcrossBody(sample.target) : [...sample.target];
    const [minimumElbow, maximumElbow] = G1_ARM_ELBOW_CLEARANCE_RANGE_RAD;
    let adjustedElbow = false;
    for (const jointIndex of [3, 8]) {
      const bounded = Math.min(maximumElbow, Math.max(minimumElbow, target[jointIndex]));
      if (bounded !== target[jointIndex]) {
        target[jointIndex] = bounded;
        adjustedElbow = true;
      }
    }
    if (adjustedElbow) adjustedElbowKeyframeCount += 1;
    return {
      id: `keyframe-${sourceIndex}-${direction}-${index + 1}`,
      target_rad: target,
      hold_seconds: 0,
    };
  });
  const transitions = keyframes.map((frame, index) => {
    const from = index === 0 ? DEFAULT_ARM_POSE_RAD : keyframes[index - 1].target_rad;
    const sourceDuration = motionType === 'pose'
      ? keyframeSamples[index].time
      : keyframeSamples[index].time - (keyframeSamples[index - 1]?.time ?? 0);
    const maximumDelta = Math.max(...frame.target_rad.map(
      (position, jointIndex) => Math.abs(position - from[jointIndex]),
    ));
    const duration = motionType === 'pose'
      ? Math.max(ARM_CONTROL_PERIOD_SECONDS, sourceDuration, maximumDelta / 30)
      : index === 0
        ? Math.max(ARM_CONTROL_PERIOD_SECONDS, maximumDelta / 30)
        : sourceDuration;
    return {
      id: `transition-${sourceIndex}-${direction}-${index + 1}`,
      from_keyframe_id: index === 0 ? null : keyframes[index - 1].id,
      to_keyframe_id: frame.id,
      duration_seconds: duration,
    };
  });
  const lastTarget = keyframes.at(-1).target_rad;
  const returnDelta = Math.max(...lastTarget.map(
    (position, index) => Math.abs(position - DEFAULT_ARM_POSE_RAD[index]),
  ));
  return {
    schema_version: ARM_TRAJECTORY_SCHEMA_VERSION,
    id: `legacy-${createId(recording.name)}-${direction}`,
    name,
    catalog_source: {
      id: `legacy-${createId(recording.name)}-${direction}`,
      label: `Legacy recording · ${recording.name}${flipped ? ' · flipped' : ''}`,
      ...(adjustedElbowKeyframeCount > 0
        ? {
          safety_adjustments: {
            elbow_keyframes: adjustedElbowKeyframeCount,
            elbow_range_rad: [...G1_ARM_ELBOW_CLEARANCE_RANGE_RAD],
          },
        }
        : {}),
    },
    trajectory_profile: 'recorded_linear',
    motion_type: motionType,
    keyframes,
    transitions,
    return_transition_seconds: Math.max(
      ARM_CONTROL_PERIOD_SECONDS,
      returnDelta / 3,
    ),
    preview_sample_hz: 15,
    ending: { behavior: 'release_in_final' },
    lifecycle: {
      test_status: 'untested',
      test_evidence: null,
      approved: false,
      published_command: null,
    },
    editor: {
      selected_keyframe_id: keyframes[0].id,
      playback_time_seconds: 0,
      is_playing: false,
    },
  };
}

export function buildLegacyArmMotionWorkspaces(collection) {
  if (
    collection?.format !== LEGACY_ARM_RECORDING_COLLECTION_FORMAT
    || collection.version !== 1
    || collection.robot_model !== 'unitree_g1_23dof'
    || !Array.isArray(collection.recordings)
  ) {
    throw new Error('Select a supported Legacy G1 recorded-motions collection.');
  }
  const workspaces = [];
  const holdPresets = new Set(G1_ARM_HOLD_PRESETS);
  collection.recordings.forEach((recording, sourceIndex) => {
    if (
      recording?.controller_version !== 'legacy'
      || typeof recording.name !== 'string'
      || !recording.name.trim()
      || !Array.isArray(recording.joint_names)
      || new Set(recording.joint_names).size !== recording.joint_names.length
    ) {
      throw new Error(`Legacy recording ${sourceIndex + 1} has unsupported controller or joint metadata.`);
    }
    const jointIndexes = G1_ARM_JOINT_NAMES.map((jointName) => (
      recording.joint_names.indexOf(jointName)
    ));
    if (jointIndexes.some((jointIndex) => jointIndex < 0)) {
      throw new Error(`Legacy recording "${recording.name}" is missing a G1 arm joint.`);
    }
    const targets = getArmTargets(recording, jointIndexes);
    const action = getRecordingAction(recording);
    const motionType = action && holdPresets.has(action) ? 'pose' : 'gesture';
    workspaces.push(
      makeWorkspace(recording, targets, motionType, false, sourceIndex),
      makeWorkspace(recording, targets, motionType, true, sourceIndex),
    );
  });
  return workspaces;
}
