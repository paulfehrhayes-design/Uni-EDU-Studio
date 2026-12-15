import {
  ARM_CONTROL_PERIOD_SECONDS,
  ARM_MAX_KEYFRAMES,
  ARM_TRAJECTORY_SCHEMA_VERSION,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
  defaultArmTransitionSeconds,
} from './g1ArmTrajectory.js';
import {
  mirrorG1ArmTargetAcrossBody,
} from './g1ArmKinematics.js';

export const LEGACY_ARM_RECORDING_COLLECTION_FORMAT = 'uni-edu-studio/g1-motion-recordings';

const LEGACY_ACTION_MAPPINGS = Object.freeze([
  {
    action: 'clap',
    recording: 'Clap Legacy',
    command: 'robot.arm_action("clap")',
    motionType: 'gesture',
    gestureEndFrameIndex: 42,
  },
  {
    action: 'face wave',
    recording: 'Face Wave Legacy',
    command: 'robot.arm_action("face wave")',
    motionType: 'gesture',
    gestureEndFrameIndex: 41,
  },
  {
    action: 'hands up',
    recording: 'Hands Up Then Release Arms Legacy',
    command: 'robot.arm_action("hands up")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 44,
    poseHoldSeconds: 0.079,
    releaseStartFrameIndex: 46,
    restFrameIndex: 58,
    releaseStartDurationSeconds: 0.074,
  },
  {
    action: 'high five',
    recording: 'High Five Then Release Legacy',
    command: 'robot.arm_action("high five")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 16,
    poseHoldSeconds: 2.227,
    releaseStartFrameIndex: 46,
    restFrameIndex: 55,
    releaseStartDurationSeconds: 0.072,
  },
  {
    action: 'high wave',
    recording: 'High Wave Legacy',
    command: 'robot.arm_action("high wave")',
    motionType: 'gesture',
    gestureEndFrameIndex: 81,
  },
  {
    action: 'hug',
    recording: 'Hug then Release Legacy',
    command: 'robot.arm_action("hug")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 36,
    poseHoldSeconds: 1.136,
    releaseStartFrameIndex: 51,
    restFrameIndex: 63,
    releaseStartDurationSeconds: 0.075,
  },
  {
    action: 'left kiss',
    recording: 'Left Kiss Legacy',
    command: 'robot.arm_action("left kiss")',
    motionType: 'gesture',
    gestureEndFrameIndex: 48,
  },
  {
    action: 'reject',
    recording: 'Reject then Release Legacy',
    command: 'robot.arm_action("reject")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 13,
    poseHoldSeconds: 2.137,
    releaseStartFrameIndex: 39,
    restFrameIndex: 48,
    releaseStartDurationSeconds: 0.752,
  },
  {
    action: 'right hand up',
    recording: 'Right Hand Up Then Release Legacy',
    command: 'robot.arm_action("right hand up")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 41,
    poseHoldSeconds: 0.180,
    releaseStartFrameIndex: 44,
    restFrameIndex: 57,
    releaseStartDurationSeconds: 0.078,
  },
  {
    action: 'right kiss',
    recording: 'Right Kiss Legacy',
    command: 'robot.arm_action("right kiss")',
    motionType: 'gesture',
    gestureEndFrameIndex: 54,
  },
  {
    action: 'shake hand',
    recording: 'Shake Hands and Release Legacy',
    command: 'robot.arm_action("shake hand")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 43,
    poseHoldSeconds: 0.256,
    releaseStartFrameIndex: 47,
    restFrameIndex: 58,
    releaseStartDurationSeconds: 0.077,
  },
  {
    action: 'two-hand kiss',
    recording: 'Two Hand Kiss Legacy',
    command: 'robot.arm_action("two-hand kiss")',
    motionType: 'gesture',
    gestureEndFrameIndex: 48,
  },
  {
    action: 'x-ray',
    recording: 'X-ray then Release Legacy',
    command: 'robot.arm_action("x-ray")\nrobot.arm_action("release arm")',
    motionType: 'pose',
    poseFrameIndex: 16,
    poseHoldSeconds: 6.630,
    releaseStartFrameIndex: 41,
    restFrameIndex: 41,
    releaseStartDurationSeconds: 0.500,
  },
]);

const SUPPORTING_CAPTURE_COMMANDS = Object.freeze({
  'Hands Up Legacy': 'robot.arm_action("hands up")',
  'High Five Legacy': 'robot.arm_action("high five")',
  'Hug Legacy': 'robot.arm_action("hug")',
  'Reject Legacy': 'robot.arm_action("reject")',
  'Right Hand Up Legacy': 'robot.arm_action("right hand up")',
  'Shake Hands Legacy': 'robot.arm_action("shake hand")',
  'X-ray Legacy': 'robot.arm_action("x-ray")',
});

function createId(value) {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 80);
}

function getArmTargets(recording, jointIndexes, waistJointIndex) {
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
      || (waistJointIndex >= 0 && !Number.isFinite(frame.positions_rad[waistJointIndex]))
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
      ...(waistJointIndex >= 0
        ? { waist_yaw_rad: frame.positions_rad[waistJointIndex] }
        : {}),
    };
  });
}

function makeWorkspace(recording, targets, mapping, flipped, sourceIndex) {
  const { action, motionType } = mapping;
  const direction = flipped ? 'flipped' : 'original';
  const name = `${action}${flipped ? ' (Flipped)' : ''}`;
  const keyframeSamples = motionType === 'pose'
    ? [targets[mapping.poseFrameIndex]]
    : targets.slice(0, mapping.gestureEndFrameIndex + 1);
  if (
    keyframeSamples.some((sample) => !sample)
    || (motionType === 'gesture' && (
      !Number.isInteger(mapping.gestureEndFrameIndex)
      || mapping.gestureEndFrameIndex < 1
      || mapping.gestureEndFrameIndex >= targets.length
    ))
    || (motionType === 'pose' && (
      !targets[mapping.releaseStartFrameIndex]
      || !targets[mapping.restFrameIndex]
      || mapping.poseFrameIndex > mapping.releaseStartFrameIndex
      || mapping.releaseStartFrameIndex > mapping.restFrameIndex
    ))
  ) {
    throw new Error(`The manually selected pose or gesture boundary for "${recording.name}" is missing.`);
  }
  if (motionType === 'gesture') {
    const lastGestureSample = keyframeSamples.at(-1);
    const initialGestureSample = targets[0];
    const distanceFromRest = Math.max(
      ...lastGestureSample.target.map((position, index) => (
        Math.abs(position - initialGestureSample.target[index])
      )),
      Math.abs(
        (lastGestureSample.waist_yaw_rad ?? 0)
        - (initialGestureSample.waist_yaw_rad ?? 0),
      ),
    );
    if (distanceFromRest > 0.12) {
      throw new Error(`The manually selected gesture endpoint for "${recording.name}" is not at rest.`);
    }
  }
  const keyframes = keyframeSamples.map((sample, index) => {
    const target = flipped ? mirrorG1ArmTargetAcrossBody(sample.target) : [...sample.target];
    const waistYaw = Number.isFinite(sample.waist_yaw_rad)
      ? sample.waist_yaw_rad * (flipped ? -1 : 1)
      : undefined;
    return {
      id: `keyframe-${sourceIndex}-${direction}-${index + 1}`,
      target_rad: target,
      ...(waistYaw === undefined ? {} : { waist_yaw_rad: waistYaw }),
      hold_seconds: motionType === 'pose' ? mapping.poseHoldSeconds : 0,
    };
  });
  const returnSamples = motionType === 'pose'
    ? targets.slice(mapping.releaseStartFrameIndex, mapping.restFrameIndex + 1)
      .map((sample, index) => {
        const sourceFrameIndex = mapping.releaseStartFrameIndex + index;
        const target = flipped ? mirrorG1ArmTargetAcrossBody(sample.target) : [...sample.target];
        const waistYaw = Number.isFinite(sample.waist_yaw_rad)
          ? sample.waist_yaw_rad * (flipped ? -1 : 1)
          : undefined;
        const previousSample = targets[sourceFrameIndex - 1];
        return {
          id: `release-${sourceIndex}-${direction}-${index + 1}`,
          target_rad: target,
          ...(waistYaw === undefined ? {} : { waist_yaw_rad: waistYaw }),
          transition_seconds: index === 0
            ? mapping.releaseStartDurationSeconds
            : sample.time - previousSample.time,
        };
      })
    : [];
  const finalReturnTarget = returnSamples.at(-1)?.target_rad || keyframes.at(-1).target_rad;
  const finalReturnWaistYaw = returnSamples.at(-1)?.waist_yaw_rad
    ?? keyframes.at(-1).waist_yaw_rad
    ?? 0;
  const finalReturnDuration = defaultArmTransitionSeconds(
    finalReturnTarget,
    DEFAULT_ARM_POSE_RAD,
    'recorded_linear',
    finalReturnWaistYaw,
    0,
  );
  const transitions = keyframes.map((frame, index) => {
    const from = index === 0 ? DEFAULT_ARM_POSE_RAD : keyframes[index - 1].target_rad;
    const fromWaistYaw = index === 0 ? 0 : keyframes[index - 1].waist_yaw_rad ?? 0;
    const toWaistYaw = frame.waist_yaw_rad ?? 0;
    const sourceDuration = motionType === 'pose'
      ? keyframeSamples[index].time
      : keyframeSamples[index].time - (keyframeSamples[index - 1]?.time ?? 0);
    const maximumDelta = Math.max(...frame.target_rad.map(
      (position, jointIndex) => Math.abs(position - from[jointIndex]),
    ), Math.abs(toWaistYaw - fromWaistYaw));
    const duration = motionType === 'pose'
      ? Math.max(ARM_CONTROL_PERIOD_SECONDS, sourceDuration, maximumDelta / 30)
      : index === 0
        ? Math.max(ARM_CONTROL_PERIOD_SECONDS, maximumDelta / 30)
        : Math.max(sourceDuration, maximumDelta / 30);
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
  ), Math.abs(keyframes.at(-1).waist_yaw_rad ?? 0));
  return {
    schema_version: ARM_TRAJECTORY_SCHEMA_VERSION,
    id: `legacy-${createId(action)}-${direction}`,
    name,
    catalog_source: {
    id: `legacy-${createId(action)}-${direction}`,
    label: `Legacy recording · ${recording.name}${flipped ? ' · flipped' : ''}`,
    },
    trajectory_profile: 'recorded_linear',
    motion_type: motionType,
    keyframes,
    transitions,
    return_samples: returnSamples,
    return_transition_seconds: returnSamples.length
      ? finalReturnDuration
      : Math.max(ARM_CONTROL_PERIOD_SECONDS, returnDelta / 3),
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
  const recordingsByName = new Map(
    collection.recordings.map((recording) => [recording?.name, recording]),
  );
  const mappedNames = new Set(LEGACY_ACTION_MAPPINGS.map(({ recording }) => recording));
  const expectedNames = new Set([...mappedNames, ...Object.keys(SUPPORTING_CAPTURE_COMMANDS)]);
  if (
    recordingsByName.size !== collection.recordings.length
    || collection.recordings.length !== expectedNames.size
    || collection.recordings.some((recording) => !expectedNames.has(recording?.name))
  ) {
    throw new Error('Legacy recording collection does not match the manually reviewed action list.');
  }
  for (const [name, command] of Object.entries(SUPPORTING_CAPTURE_COMMANDS)) {
    if (recordingsByName.get(name)?.command !== command) {
      throw new Error(`Supporting capture "${name}" does not match the manually reviewed command list.`);
    }
  }
  const workspaces = [];
  LEGACY_ACTION_MAPPINGS.forEach((mapping, sourceIndex) => {
    const recording = recordingsByName.get(mapping.recording);
    if (
      recording?.controller_version !== 'legacy'
      || typeof recording.name !== 'string'
      || !recording.name.trim()
      || !Array.isArray(recording.joint_names)
      || new Set(recording.joint_names).size !== recording.joint_names.length
    ) {
      throw new Error(`Legacy recording ${sourceIndex + 1} has unsupported controller or joint metadata.`);
    }
    if (recording.command !== mapping.command) {
      throw new Error(`Legacy command for "${recording.name}" does not match its manually reviewed action mapping.`);
    }
    const jointIndexes = G1_ARM_JOINT_NAMES.map((jointName) => (
      recording.joint_names.indexOf(jointName)
    ));
    if (jointIndexes.some((jointIndex) => jointIndex < 0)) {
      throw new Error(`Legacy recording "${recording.name}" is missing a G1 arm joint.`);
    }
    const targets = getArmTargets(
      recording,
      jointIndexes,
      recording.joint_names.indexOf('waist_yaw_joint'),
    );
    workspaces.push(
      makeWorkspace(recording, targets, mapping, false, sourceIndex),
      makeWorkspace(recording, targets, mapping, true, sourceIndex),
    );
  });
  return workspaces;
}
