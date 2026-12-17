import {
  ARM_MAX_KEYFRAMES,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
  createArmMotionWorkspace,
  minimumArmTransitionSeconds,
} from './g1ArmTrajectory.js';
import {
  isG1ArmTransitionCollisionFree,
  mirrorG1ArmTargetAcrossBody,
} from './g1ArmKinematics.js';

export const LEGACY_ARM_RECORDING_COLLECTION_FORMAT = 'uni-edu-studio/g1-motion-recordings';
const GESTURE_SIMPLIFICATION_TOLERANCE_RAD = 0.06;

const LEGACY_ACTION_MAPPINGS = Object.freeze([
  {
    action: 'clap',
    recording: 'Clap Legacy',
    command: 'robot.arm_action("clap")',
    motionType: 'gesture',
    gestureEndFrameIndex: 42,
    jointAdjustments: [{ jointIndex: 0, offsetRad: 0.01 }],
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
    jointAdjustments: [{ jointIndex: 6, offsetRad: -0.06 }],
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
  },
  {
    action: 'right kiss',
    recording: 'Right Kiss Legacy',
    command: 'robot.arm_action("right kiss")',
    motionType: 'gesture',
    gestureEndFrameIndex: 54,
    jointAdjustments: [{ jointIndex: 8, offsetRad: 0.01 }],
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
  },
  {
    action: 'two-hand kiss',
    recording: 'Two Hand Kiss Legacy',
    command: 'robot.arm_action("two-hand kiss")',
    motionType: 'gesture',
    gestureEndFrameIndex: 48,
    jointAdjustments: [{ jointIndex: 8, offsetRad: 0.07 }],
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
    jointAdjustments: [{ jointIndex: 1, offsetRad: 0.10 }],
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

function mapSampleToWorkspace(sample, flipped) {
  return {
    target: flipped ? mirrorG1ArmTargetAcrossBody(sample.target) : [...sample.target],
    ...(Number.isFinite(sample.waist_yaw_rad)
      ? { waist_yaw_rad: sample.waist_yaw_rad * (flipped ? -1 : 1) }
      : {}),
    time: sample.time,
    source_index: sample.source_index,
  };
}

function adjustTargetsForAction(targets, adjustments = []) {
  if (!adjustments.length) return targets;
  return targets.map((sample) => {
    const target = [...sample.target];
    for (const { jointIndex, offsetRad } of adjustments) {
      target[jointIndex] += offsetRad;
    }
    return { ...sample, target };
  });
}

function simplifyMotionSamples(samples) {
  const selectedIndexes = new Set([0, samples.length - 1]);
  const selectCurvePoints = (startIndex, endIndex) => {
    const start = samples[startIndex];
    const end = samples[endIndex];
    const duration = end.time - start.time;
    let maximumError = GESTURE_SIMPLIFICATION_TOLERANCE_RAD;
    let maximumErrorIndex = -1;
    for (let index = startIndex + 1; index < endIndex; index += 1) {
      const sample = samples[index];
      const progress = (sample.time - start.time) / duration;
      const targetError = Math.max(...sample.target.map((position, jointIndex) => (
        Math.abs(position - (
          start.target[jointIndex]
          + (end.target[jointIndex] - start.target[jointIndex]) * progress
        ))
      )));
      const waistError = sample.waist_yaw_rad === undefined
        ? 0
        : Math.abs(sample.waist_yaw_rad - (
          (start.waist_yaw_rad ?? 0)
          + ((end.waist_yaw_rad ?? 0) - (start.waist_yaw_rad ?? 0)) * progress
        ));
      const error = Math.max(targetError, waistError);
      if (error > maximumError) {
        maximumError = error;
        maximumErrorIndex = index;
      }
    }
    const transitionIsSafe = isG1ArmTransitionCollisionFree(
      start.target,
      end.target,
      start.waist_yaw_rad ?? 0,
      end.waist_yaw_rad ?? 0,
    );
    if (endIndex - startIndex > 1 && (maximumErrorIndex >= 0 || !transitionIsSafe)) {
      const splitIndex = maximumErrorIndex >= 0
        ? maximumErrorIndex
        : Math.floor((startIndex + endIndex) / 2);
      selectedIndexes.add(splitIndex);
      selectCurvePoints(startIndex, splitIndex);
      selectCurvePoints(splitIndex, endIndex);
    }
  };
  selectCurvePoints(0, samples.length - 1);
  return [...selectedIndexes].sort((a, b) => a - b);
}

function makeWorkspace(recording, targets, mapping, flipped, sourceIndex) {
  const { action, motionType } = mapping;
  const direction = flipped ? 'flipped' : 'original';
  const name = `${action}${flipped ? ' (Flipped)' : ''}`;
  const sourceKeyframeSamples = motionType === 'pose'
    ? [{ sample: targets[mapping.poseFrameIndex], sourceIndex: mapping.poseFrameIndex }]
    : targets.slice(0, mapping.gestureEndFrameIndex + 1)
      .map((sample, sourceSampleIndex) => ({ sample, sourceIndex: sourceSampleIndex }));
  if (
    sourceKeyframeSamples.some(({ sample }) => !sample)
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
    const lastGestureSample = sourceKeyframeSamples.at(-1).sample;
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
  const actionSamples = sourceKeyframeSamples.map(({ sample, sourceIndex: sampleIndex }) => ({
    ...mapSampleToWorkspace({ ...sample, source_index: sampleIndex }, flipped),
  }));
  const selectedSamples = motionType === 'pose'
    ? actionSamples
    : simplifyMotionSamples(actionSamples).slice(1).map((sampleIndex) => actionSamples[sampleIndex]);
  const generatedWorkspace = createArmMotionWorkspace(name, {
    targets: selectedSamples.map((sample) => sample.target),
    holdSecondsByTarget: selectedSamples.map(
      () => (motionType === 'pose' ? mapping.poseHoldSeconds : 0),
    ),
  });
  const keyframes = generatedWorkspace.keyframes.map((frame, index) => {
    const sample = selectedSamples[index];
    return {
      ...frame,
      id: `keyframe-${sourceIndex}-${direction}-${sample.source_index + 1}`,
      ...(sample.waist_yaw_rad === undefined ? {} : { waist_yaw_rad: sample.waist_yaw_rad }),
    };
  });
  const transitions = keyframes.map((frame, index) => {
    const from = index === 0 ? DEFAULT_ARM_POSE_RAD : keyframes[index - 1].target_rad;
    const fromWaistYaw = index === 0 ? 0 : keyframes[index - 1].waist_yaw_rad ?? 0;
    const toWaistYaw = frame.waist_yaw_rad ?? 0;
    const previousSampleTime = index === 0 ? 0 : selectedSamples[index - 1].time;
    const recordedDuration = selectedSamples[index].time - previousSampleTime;
    return {
      id: `transition-${sourceIndex}-${direction}-${frame.id}`,
      from_keyframe_id: index === 0 ? null : keyframes[index - 1].id,
      to_keyframe_id: frame.id,
      duration_seconds: Math.max(recordedDuration, minimumArmTransitionSeconds(
        from,
        frame.target_rad,
        'recorded_linear',
        fromWaistYaw,
        toWaistYaw,
      )),
    };
  });
  const returnPathSamples = motionType === 'pose'
    ? [
      actionSamples[0],
      ...targets.slice(mapping.releaseStartFrameIndex, mapping.restFrameIndex + 1)
        .map((sample, index) => mapSampleToWorkspace({
          ...sample,
          source_index: mapping.releaseStartFrameIndex + index,
        }, flipped)),
    ]
    : [];
  const selectedReturnSamples = returnPathSamples.length > 1
    ? simplifyMotionSamples(returnPathSamples).slice(1)
      .map((sampleIndex) => returnPathSamples[sampleIndex])
    : [];
  let previousReturnTarget = keyframes.at(-1).target_rad;
  let previousReturnWaistYaw = keyframes.at(-1).waist_yaw_rad ?? 0;
  let previousReturnSourceTime = actionSamples[0].time;
  const returnSamples = selectedReturnSamples.map((sample, index) => {
    const waistYaw = sample.waist_yaw_rad ?? 0;
    const nextSourceTime = sample.time;
    const recordedDuration = index === 0
      ? nextSourceTime - (previousReturnSourceTime + mapping.poseHoldSeconds)
      : nextSourceTime - previousReturnSourceTime;
    const transitionSeconds = Math.max(recordedDuration, minimumArmTransitionSeconds(
      previousReturnTarget,
      sample.target,
      'recorded_linear',
      previousReturnWaistYaw,
      waistYaw,
    ));
    previousReturnTarget = sample.target;
    previousReturnWaistYaw = waistYaw;
    previousReturnSourceTime = nextSourceTime;
    return {
      id: `release-${sourceIndex}-${direction}-${sample.source_index + 1}`,
      target_rad: sample.target,
      ...(sample.waist_yaw_rad === undefined ? {} : { waist_yaw_rad: sample.waist_yaw_rad }),
      transition_seconds: transitionSeconds,
    };
  });
  const lastFrame = keyframes.at(-1);
  const finalWaistYaw = returnSamples.at(-1)?.waist_yaw_rad ?? lastFrame.waist_yaw_rad ?? 0;
  const returnTransitionSeconds = minimumArmTransitionSeconds(
    returnSamples.at(-1)?.target_rad ?? lastFrame.target_rad,
    DEFAULT_ARM_POSE_RAD,
    'recorded_linear',
    finalWaistYaw,
    0,
  );
  return {
    ...generatedWorkspace,
    id: `legacy-${createId(action)}-${direction}`,
    name,
    source_recording: {
      id: `legacy-${createId(action)}-${direction}`,
      label: `Legacy recording · ${recording.name}${flipped ? ' · flipped' : ''}`,
    },
    trajectory_profile: 'recorded_linear',
    motion_type: motionType,
    keyframes,
    transitions,
    return_samples: returnSamples,
    return_transition_seconds: returnTransitionSeconds,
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
    const targets = adjustTargetsForAction(
      getArmTargets(
        recording,
        jointIndexes,
        recording.joint_names.indexOf('waist_yaw_joint'),
      ),
      mapping.jointAdjustments,
    );
    workspaces.push(
      makeWorkspace(recording, targets, mapping, false, sourceIndex),
      makeWorkspace(recording, targets, mapping, true, sourceIndex),
    );
  });
  return workspaces;
}
