import {
  G1_ARM_JOINT_LIMITS,
  G1_WAIST_YAW_LIMITS,
  G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
} from './g1ArmJointLimits.js';
import {
  getG1ArmTargetCollisionDetails,
  getG1ArmTargetCollisionJointIndexes,
  getG1ArmTransitionCollisionDetails,
  getG1ArmTransitionCollisionJointIndexes,
  isG1ArmTargetCollisionFree,
  isG1ArmTransitionCollisionFree,
} from './g1ArmKinematics.js';

export const ARM_TRAJECTORY_SCHEMA_VERSION = 2;
export const ARM_SDK_TARGET_RATE_HZ = 250;
export const ARM_MAX_JOINT_SPEED_RAD_PER_SECOND = 30;
export const ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND = 3;
export const ARM_CONTROL_PERIOD_SECONDS = 1 / ARM_SDK_TARGET_RATE_HZ;
export const ARM_PREVIEW_SAMPLE_RATES_HZ = Object.freeze([5, 10, 15, 20, 30, 60]);
export const ARM_MAX_KEYFRAMES = 128;
export const ARM_TRAJECTORY_PROFILES = Object.freeze(['smoothstep', 'recorded_linear']);

function peakSpeedMultiplier(profile) {
  if (profile === 'smoothstep' || profile === 'ruckig') return 1.5;
  if (profile === 'recorded_linear' || profile === 'ruckig') return 1;
  throw new Error('Arm trajectory profile is unsupported.');
}

export function armMotionInterpolationProgress(progress, profile) {
  if (profile === 'recorded_linear') return progress;
  return progress * progress * (3 - 2 * progress);
}

function interpolateProgress(progress, profile) {
  return armMotionInterpolationProgress(progress, profile);
}

function getNaturalizedSample(workspace, segmentId, elapsedSeconds) {
  const segment = workspace.naturalization?.segments?.find((item) => item.id === segmentId);
  if (!segment || !Array.isArray(segment.time_seconds) || !Array.isArray(segment.positions_rad)) {
    return null;
  }
  const { time_seconds: times, positions_rad: samples } = segment;
  let low = 0;
  let high = times.length - 1;
  const time = Math.max(0, Math.min(elapsedSeconds, segment.duration_seconds));
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (times[middle] < time) low = middle + 1;
    else high = middle;
  }
  const next = low;
  const previous = Math.max(0, next - 1);
  const span = times[next] - times[previous];
  const progress = span > 0 ? (time - times[previous]) / span : 1;
  return samples[previous].map((position, index) => (
    position + (samples[next][index] - position) * progress
  ));
}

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

function hasValidJointPositions(target) {
  return Array.isArray(target)
    && target.length === G1_ARM_JOINT_NAMES.length
    && target.every((position, index) => {
      const [minimum, maximum] = G1_ARM_JOINT_LIMITS[index];
      return Number.isFinite(position) && position >= minimum && position <= maximum;
    });
}

function isValidTarget(target) {
  return hasValidJointPositions(target) && isG1ArmTargetCollisionFree(target);
}

function maximumMotionDelta(from, to, fromWaistYawRad = 0, toWaistYawRad = 0) {
  return Math.max(
    ...from.map((position, index) => Math.abs(to[index] - position)),
    Math.abs(toWaistYawRad - fromWaistYawRad),
  );
}

function waistYawIsValid(value) {
  return Number.isFinite(value)
    && value >= G1_WAIST_YAW_LIMITS[0]
    && value <= G1_WAIST_YAW_LIMITS[1];
}

function workspaceUsesWaist(workspace) {
  return workspace.keyframes.some((frame) => Number.isFinite(frame.waist_yaw_rad))
    || (workspace.return_samples || []).some((sample) => Number.isFinite(sample.waist_yaw_rad));
}

export function maximumArmMotionDelta(from, to, fromWaistYawRad = 0, toWaistYawRad = 0) {
  if (!hasValidJointPositions(from) || !hasValidJointPositions(to)
      || !waistYawIsValid(fromWaistYawRad) || !waistYawIsValid(toWaistYawRad)) {
    throw new Error('Both poses must contain valid arm and waist joint angles.');
  }
  return maximumMotionDelta(from, to, fromWaistYawRad, toWaistYawRad);
}

export function minimumArmTransitionSeconds(
  from,
  to,
  profile = 'recorded_linear',
  fromWaistYawRad = 0,
  toWaistYawRad = 0,
) {
  if (!hasValidJointPositions(from) || !hasValidJointPositions(to)) {
    throw new Error('Both arm poses must contain ten joint angles within the G1 limits.');
  }
  if (!waistYawIsValid(fromWaistYawRad) || !waistYawIsValid(toWaistYawRad)) {
    throw new Error('Waist yaw must be within the G1 joint limits.');
  }
  const maximumArmDelta = Math.max(...from.map((position, index) => Math.abs(to[index] - position)));
  const waistDelta = Math.abs(toWaistYawRad - fromWaistYawRad);
  const speedMultiplier = peakSpeedMultiplier(profile);
  return Math.max(
    ARM_CONTROL_PERIOD_SECONDS,
    (maximumArmDelta * speedMultiplier) / ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
    (waistDelta * speedMultiplier) / G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
  );
}

function maximumProgressStep(steps, profile) {
  if (profile === 'recorded_linear') return 1 / steps;
  const indexes = new Set([
    Math.max(1, Math.floor(steps / 2)),
    Math.max(1, Math.ceil(steps / 2)),
  ]);
  return Math.max(...[...indexes].map((index) => (
    interpolateProgress(index / steps, profile)
    - interpolateProgress((index - 1) / steps, profile)
  )));
}

export function armTransitionPeakSpeedForDuration(
  from,
  to,
  duration,
  profile = 'recorded_linear',
  fromWaistYawRad = 0,
  toWaistYawRad = 0,
) {
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error('Arm transition duration must be positive.');
  }
  const steps = Math.max(
    1,
    Math.ceil(duration / ARM_CONTROL_PERIOD_SECONDS - 1e-9),
  );
  return maximumArmMotionDelta(from, to, fromWaistYawRad, toWaistYawRad)
    * maximumProgressStep(steps, profile)
    / ARM_CONTROL_PERIOD_SECONDS;
}

function durationForMaximumDeltaAtSpeed(
  maximumDelta,
  speed,
  profile,
  minimumDuration = 0,
) {
  const idealDuration = Math.max(
    ARM_CONTROL_PERIOD_SECONDS,
    minimumDuration,
    (maximumDelta * peakSpeedMultiplier(profile)) / speed,
  );
  if (idealDuration > 3600) {
    throw new Error('That speed would require a transition longer than 3600 seconds.');
  }
  const idealSteps = Math.max(
    1,
    Math.ceil(idealDuration / ARM_CONTROL_PERIOD_SECONDS - 1e-9),
  );
  const minimumSteps = Math.max(
    1,
    Math.ceil(minimumDuration / ARM_CONTROL_PERIOD_SECONDS - 1e-9),
  );
  let best = null;
  const firstCandidate = Math.max(minimumSteps, idealSteps - 3);
  const lastCandidate = Math.min(
    Math.floor(3600 / ARM_CONTROL_PERIOD_SECONDS),
    idealSteps + 3,
  );
  for (let steps = firstCandidate; steps <= lastCandidate; steps += 1) {
    const peakSpeed = maximumDelta
      * maximumProgressStep(steps, profile)
      / ARM_CONTROL_PERIOD_SECONDS;
    if (
      peakSpeed <= speed + 1e-9
      && (!best || peakSpeed > best.peakSpeed + 1e-9
        || (Math.abs(peakSpeed - best.peakSpeed) <= 1e-9 && steps < best.steps))
    ) {
      best = { steps, peakSpeed };
    }
  }
  for (let steps = lastCandidate + 1; !best; steps += 1) {
    if (steps * ARM_CONTROL_PERIOD_SECONDS > 3600) {
      throw new Error('That speed would require a transition longer than 3600 seconds.');
    }
    const peakSpeed = maximumDelta
      * maximumProgressStep(steps, profile)
      / ARM_CONTROL_PERIOD_SECONDS;
    if (peakSpeed <= speed + 1e-9) best = { steps, peakSpeed };
  }
  return best.steps * ARM_CONTROL_PERIOD_SECONDS;
}

export function maximumArmJointDelta(from, to) {
  if (!isValidTarget(from) || !isValidTarget(to)) {
    throw new Error('Both arm poses must contain ten joint angles within the G1 limits.');
  }
  return Math.max(...from.map((position, index) => Math.abs(to[index] - position)));
}

export function defaultArmTransitionSeconds(
  from,
  to,
  profile = 'recorded_linear',
  fromWaistYawRad = 0,
  toWaistYawRad = 0,
) {
  return armTransitionDurationForSpeed(
    from,
    to,
    ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    profile,
    fromWaistYawRad,
    toWaistYawRad,
  );
}

export function armTransitionDurationForSpeed(
  from,
  to,
  speed,
  profile = 'recorded_linear',
  fromWaistYawRad = 0,
  toWaistYawRad = 0,
) {
  if (!Number.isFinite(speed) || speed <= 0 || speed > ARM_MAX_JOINT_SPEED_RAD_PER_SECOND) {
    throw new Error(`Arm transition speed must be above 0 and no greater than ${ARM_MAX_JOINT_SPEED_RAD_PER_SECOND} rad/s.`);
  }
  return durationForMaximumDeltaAtSpeed(
    maximumArmMotionDelta(from, to, fromWaistYawRad, toWaistYawRad),
    speed,
    profile,
  );
}

export function armTransitionSpeedForDuration(
  from,
  to,
  duration,
  profile = 'recorded_linear',
  fromWaistYawRad = 0,
  toWaistYawRad = 0,
) {
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error('Arm transition duration must be positive.');
  }
  return armTransitionPeakSpeedForDuration(
    from,
    to,
    duration,
    profile,
    fromWaistYawRad,
    toWaistYawRad,
  );
}

export function armMotionPlaybackTransitionSeconds(
  plannedDuration,
  maximumJointDelta,
  speedRadS = null,
  useRecordedTiming = false,
  profile = 'smoothstep',
) {
  if (
    !Number.isFinite(plannedDuration)
    || plannedDuration < 0
    || !Number.isFinite(maximumJointDelta)
    || maximumJointDelta < 0
    || (speedRadS !== null && (!Number.isFinite(speedRadS) || speedRadS <= 0))
  ) {
    throw new Error('Arm playback timing values must be finite and non-negative, with an optional positive speed.');
  }
  if (useRecordedTiming || speedRadS === null) {
    return Math.ceil(
      Math.max(ARM_CONTROL_PERIOD_SECONDS, plannedDuration) / ARM_CONTROL_PERIOD_SECONDS - 1e-9,
    ) * ARM_CONTROL_PERIOD_SECONDS;
  }
  const boundedSpeed = Math.min(speedRadS, ARM_MAX_JOINT_SPEED_RAD_PER_SECOND);
  const minimumDuration = Math.max(
    ARM_CONTROL_PERIOD_SECONDS,
    plannedDuration * ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND / boundedSpeed,
  );
  return durationForMaximumDeltaAtSpeed(
    maximumJointDelta,
    boundedSpeed,
    profile,
    minimumDuration,
  );
}

export function retimeArmTransitionAtConstantSpeed(
  previousFrom,
  previousTo,
  previousDuration,
  nextFrom,
  nextTo,
  profile = 'recorded_linear',
  previousFromWaistYawRad = 0,
  previousToWaistYawRad = 0,
  nextFromWaistYawRad = 0,
  nextToWaistYawRad = 0,
) {
  if (!isValidTarget(previousFrom) || !isValidTarget(previousTo)
      || !isValidTarget(nextFrom) || !isValidTarget(nextTo)) {
    throw new Error('Arm transition poses must contain valid joint angles.');
  }
  const previousSpeed = Math.min(ARM_MAX_JOINT_SPEED_RAD_PER_SECOND, armTransitionSpeedForDuration(
    previousFrom,
    previousTo,
    previousDuration,
    profile,
    previousFromWaistYawRad,
    previousToWaistYawRad,
  ));
  return armTransitionDurationForSpeed(
    nextFrom,
    nextTo,
    previousSpeed || ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    profile,
    nextFromWaistYawRad,
    nextToWaistYawRad,
  );
}

function createTransitions(keyframes, durations) {
  return keyframes.map((keyframe, index) => ({
    id: `transition-${globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${index}`}`,
    from_keyframe_id: index === 0 ? null : keyframes[index - 1].id,
    to_keyframe_id: keyframe.id,
    duration_seconds: durations[index],
  }));
}

export function getArmMotionTimeline(workspace) {
  let time = 0;
  const transitions = [];
  const keyframes = workspace.keyframes.map((frame, index) => {
    const transition = workspace.transitions[index];
    const transitionStart = time;
    const arrival = transitionStart + transition.duration_seconds;
    const holdEnd = arrival + frame.hold_seconds;
    transitions.push({
      ...transition,
      index,
      start_time_seconds: transitionStart,
      end_time_seconds: arrival,
    });
    time = holdEnd;
    return {
      id: frame.id,
      arrival_time_seconds: arrival,
      hold_end_time_seconds: holdEnd,
    };
  });
  const lastTarget = workspace.keyframes.at(-1)?.target_rad || DEFAULT_ARM_POSE_RAD;
  const lastWaistYawRad = workspace.keyframes.at(-1)?.waist_yaw_rad ?? 0;
  const authoredDuration = time;
  const hasWaist = workspaceUsesWaist(workspace);
  const returnSamples = Array.isArray(workspace.return_samples)
    ? workspace.return_samples
    : [];
  let returnFromTarget = lastTarget;
  let returnFromWaistYawRad = lastWaistYawRad;
  const returnTransitions = returnSamples.map((sample, index) => {
    const start = time;
    const end = start + sample.transition_seconds;
    const transition = {
      ...sample,
      index,
      start_time_seconds: start,
      end_time_seconds: end,
      duration_seconds: sample.transition_seconds,
    };
    time = end;
    returnFromTarget = sample.target_rad;
    returnFromWaistYawRad = sample.waist_yaw_rad ?? 0;
    return transition;
  });
  const returnDuration = workspace.return_transition_seconds
    ?? defaultArmTransitionSeconds(
      returnFromTarget,
      DEFAULT_ARM_POSE_RAD,
      workspace.trajectory_profile || 'smoothstep',
      hasWaist ? returnFromWaistYawRad : 0,
    );
  const returnTransition = {
    start_time_seconds: time,
    end_time_seconds: time + returnDuration,
    duration_seconds: returnDuration,
  };
  return {
    transitions,
    keyframes,
    return_transitions: returnTransitions,
    authored_duration_seconds: authoredDuration,
    return_transition: returnTransition,
    duration_seconds: returnTransition.end_time_seconds,
  };
}

export function getArmMotionFrameAtTime(workspace, time) {
  const timeline = getArmMotionTimeline(workspace);
  const hasWaist = workspaceUsesWaist(workspace);
  const playbackTime = Math.max(0, Math.min(time, timeline.duration_seconds));
  if (playbackTime > timeline.authored_duration_seconds) {
    const last = workspace.keyframes.at(-1);
    let fromTarget = last.target_rad;
    let fromWaistYawRad = last.waist_yaw_rad ?? 0;
    for (const transition of timeline.return_transitions) {
      if (playbackTime <= transition.end_time_seconds + 1e-9) {
        const duration = transition.duration_seconds;
        const segmentPositions = workspace.trajectory_profile === 'ruckig'
          ? getNaturalizedSample(
            workspace,
            transition.id,
            playbackTime - transition.start_time_seconds,
          )
          : null;
        if (segmentPositions) {
          return {
            time: playbackTime,
            joints_rad: segmentPositions.slice(0, G1_ARM_JOINT_NAMES.length),
            ...(hasWaist ? { waist_yaw_rad: segmentPositions[G1_ARM_JOINT_NAMES.length] } : {}),
            keyframe_id: null,
            transition_id: transition.id,
            kind: 'return',
            is_keyframe: false,
            editable: false,
          };
        }
        const progress = duration > 0
          ? Math.max(0, Math.min(
            1,
            (playbackTime - transition.start_time_seconds) / duration,
          ))
          : 1;
        const amount = interpolateProgress(progress, workspace.trajectory_profile || 'smoothstep');
        return {
          time: playbackTime,
          joints_rad: fromTarget.map((position, index) => (
            position + (transition.target_rad[index] - position) * amount
          )),
          ...(hasWaist ? {
            waist_yaw_rad: fromWaistYawRad
              + ((transition.waist_yaw_rad ?? 0) - fromWaistYawRad) * amount,
          } : {}),
          keyframe_id: null,
          transition_id: transition.id,
          kind: 'return',
          is_keyframe: false,
          editable: false,
        };
      }
      fromTarget = transition.target_rad;
      fromWaistYawRad = transition.waist_yaw_rad ?? 0;
    }
    const progress = Math.max(0, Math.min(
      1,
      (playbackTime - timeline.return_transition.start_time_seconds)
        / timeline.return_transition.duration_seconds,
    ));
    const segmentPositions = workspace.trajectory_profile === 'ruckig'
      ? getNaturalizedSample(
        workspace,
        'return_to_start',
        playbackTime - timeline.return_transition.start_time_seconds,
      )
      : null;
    if (segmentPositions) {
      return {
        time: playbackTime,
        joints_rad: segmentPositions.slice(0, G1_ARM_JOINT_NAMES.length),
        ...(hasWaist ? { waist_yaw_rad: segmentPositions[G1_ARM_JOINT_NAMES.length] } : {}),
        keyframe_id: null,
        transition_id: null,
        kind: 'return',
        is_keyframe: false,
        editable: false,
      };
    }
    const amount = interpolateProgress(progress, workspace.trajectory_profile || 'smoothstep');
    return {
      time: playbackTime,
      joints_rad: fromTarget.map((position, index) => (
        position + (DEFAULT_ARM_POSE_RAD[index] - position) * amount
      )),
      keyframe_id: null,
      ...(hasWaist ? {
        waist_yaw_rad: fromWaistYawRad
          + (0 - fromWaistYawRad) * amount,
      } : {}),
      transition_id: null,
      kind: 'return',
      is_keyframe: false,
      editable: false,
    };
  }
  for (const [index, frame] of workspace.keyframes.entries()) {
    const transition = timeline.transitions[index];
    if (playbackTime <= transition.end_time_seconds + 1e-9) {
      const previousTarget = index > 0
        ? workspace.keyframes[index - 1].target_rad
        : DEFAULT_ARM_POSE_RAD;
      const previousWaistYawRad = index > 0
        ? workspace.keyframes[index - 1].waist_yaw_rad ?? 0
        : 0;
      const frameWaistYawRad = frame.waist_yaw_rad ?? 0;
      const duration = transition.duration_seconds;
      const progress = duration > 0
        ? Math.max(0, Math.min(1, (playbackTime - transition.start_time_seconds) / duration))
        : 1;
      const segmentPositions = workspace.trajectory_profile === 'ruckig'
        ? getNaturalizedSample(
          workspace,
          transition.id,
          playbackTime - transition.start_time_seconds,
        )
        : null;
      if (segmentPositions) {
        return {
          time: playbackTime,
          joints_rad: segmentPositions.slice(0, G1_ARM_JOINT_NAMES.length),
          ...(hasWaist ? { waist_yaw_rad: segmentPositions[G1_ARM_JOINT_NAMES.length] } : {}),
          keyframe_id: frame.id,
          transition_id: transition.id,
          kind: 'transition',
          is_keyframe: progress >= 1 - 1e-9,
        };
      }
      const amount = interpolateProgress(progress, workspace.trajectory_profile || 'smoothstep');
      const isKeyframe = amount >= 1 - 1e-9;
      return {
        time: playbackTime,
        joints_rad: previousTarget.map((position, jointIndex) => (
          position + (frame.target_rad[jointIndex] - position) * amount
        )),
        ...(hasWaist ? {
          waist_yaw_rad: previousWaistYawRad
            + (frameWaistYawRad - previousWaistYawRad) * amount,
        } : {}),
        keyframe_id: frame.id,
        transition_id: transition.id,
        kind: 'transition',
        is_keyframe: isKeyframe,
      };
    }
    if (playbackTime < timeline.keyframes[index].hold_end_time_seconds - 1e-9) {
      return {
        time: playbackTime,
        joints_rad: [...frame.target_rad],
        ...(hasWaist ? { waist_yaw_rad: frame.waist_yaw_rad ?? 0 } : {}),
        keyframe_id: frame.id,
        kind: 'hold',
        hold_start_time_seconds: timeline.keyframes[index].arrival_time_seconds,
      };
    }
  }
  const last = workspace.keyframes.at(-1);
  return {
    time: playbackTime,
    joints_rad: [...last.target_rad],
    ...(hasWaist ? { waist_yaw_rad: last.waist_yaw_rad ?? 0 } : {}),
    keyframe_id: last.id,
    kind: 'keyframe',
    is_keyframe: true,
  };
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
  const transitionDurations = [];
  const keyframes = initialTargets.map((target, index) => {
    if (!isValidTarget(target)) {
      throw new Error(`Arm target ${index + 1} has invalid joint values.`);
    }
    const transitionSeconds = targets === null && index === 0
      ? ARM_CONTROL_PERIOD_SECONDS
      : defaultArmTransitionSeconds(previousTarget, target, 'smoothstep');
    previousTarget = target;
    transitionDurations.push(transitionSeconds);
    return {
      id: `keyframe-${globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${index}`}`,
      target_rad: [...target],
      waist_yaw_rad: 0,
      hold_seconds: holdSecondsByTarget[index] ?? 1,
    };
  });
  return {
    schema_version: ARM_TRAJECTORY_SCHEMA_VERSION,
    id: `arm-motion-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
    name,
    ...(catalogSource ? { catalog_source: { ...catalogSource } } : {}),
    trajectory_profile: 'smoothstep',
    motion_type: initialTargets.length === 1 ? 'pose' : 'gesture',
    keyframes,
    transitions: createTransitions(keyframes, transitionDurations),
    return_transition_seconds: defaultArmTransitionSeconds(
      keyframes.at(-1).target_rad,
      DEFAULT_ARM_POSE_RAD,
      'smoothstep',
    ),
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
  const trajectoryProfile = workspace.trajectory_profile || 'smoothstep';
  const keyframes = workspace.keyframes.map((frame) => {
    const pose = { ...frame };
    delete pose.transition_seconds;
    return { ...pose };
  });
  let transitions;
  if (workspace.schema_version === 1) {
    let previousTarget = DEFAULT_ARM_POSE_RAD;
    const durations = keyframes.map((frame, index) => {
      const duration = Math.max(
        workspace.keyframes[index].transition_seconds,
        minimumArmTransitionSeconds(
          previousTarget,
          frame.target_rad,
          trajectoryProfile,
          index > 0 ? keyframes[index - 1].waist_yaw_rad ?? 0 : 0,
          frame.waist_yaw_rad ?? 0,
        ),
      );
      previousTarget = frame.target_rad;
      return duration;
    });
    transitions = createTransitions(keyframes, durations);
  } else {
    transitions = workspace.transitions?.map((transition) => ({ ...transition }));
    if (transitions) {
      let previousTarget = DEFAULT_ARM_POSE_RAD;
      transitions = transitions.map((transition, index) => {
        const duration = Math.max(
          transition.duration_seconds,
          minimumArmTransitionSeconds(
            previousTarget,
            keyframes[index].target_rad,
            trajectoryProfile,
            index > 0 ? keyframes[index - 1].waist_yaw_rad ?? 0 : 0,
            keyframes[index].waist_yaw_rad ?? 0,
          ),
        );
        previousTarget = keyframes[index].target_rad;
        return { ...transition, duration_seconds: duration };
      });
    }
  }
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
  const returnTarget = workspace.return_samples?.at(-1)?.target_rad
    || keyframes.at(-1).target_rad;
  const returnWaistYawRad = workspace.return_samples?.at(-1)?.waist_yaw_rad
    ?? (workspaceUsesWaist({ keyframes }) ? keyframes.at(-1).waist_yaw_rad ?? 0 : 0);
  return {
    ...workspace,
    schema_version: ARM_TRAJECTORY_SCHEMA_VERSION,
    trajectory_profile: trajectoryProfile,
    motion_type: workspace.motion_type || (keyframes.length === 1 ? 'pose' : 'gesture'),
    return_transition_seconds: Math.max(
      minimumArmTransitionSeconds(
        returnTarget,
        DEFAULT_ARM_POSE_RAD,
        trajectoryProfile,
        returnWaistYawRad,
      ),
      Number.isFinite(workspace.return_transition_seconds)
        ? workspace.return_transition_seconds
        : defaultArmTransitionSeconds(
          returnTarget,
          DEFAULT_ARM_POSE_RAD,
          trajectoryProfile,
          returnWaistYawRad,
        ),
    ),
    keyframes,
    transitions,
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
  const trajectoryProfile = workspace.trajectory_profile || 'smoothstep';
  peakSpeedMultiplier(trajectoryProfile);
  if (!Array.isArray(workspace.keyframes) || workspace.keyframes.length < 1
      || workspace.keyframes.length > ARM_MAX_KEYFRAMES) {
    throw new Error(`Arm motion must contain between one and ${ARM_MAX_KEYFRAMES} keyframes.`);
  }
  const returnSamples = workspace.return_samples ?? [];
  if (!Array.isArray(returnSamples) || returnSamples.length > ARM_MAX_KEYFRAMES) {
    throw new Error(`Recorded return must contain no more than ${ARM_MAX_KEYFRAMES} samples.`);
  }
  if (workspace.keyframes.length + returnSamples.length + 1 > 130) {
    throw new Error('Arm motion exceeds the 130-target physical test limit.');
  }
  const motionType = workspace.motion_type || (workspace.keyframes.length === 1 ? 'pose' : 'gesture');
  if (!['pose', 'gesture'].includes(motionType)
      || (motionType === 'pose' && workspace.keyframes.length !== 1)
      || (motionType === 'gesture' && workspace.keyframes.length < 2)) {
    throw new Error('A pose must have one target; a gesture must have at least two.');
  }
  if (!Array.isArray(workspace.transitions) || workspace.transitions.length !== workspace.keyframes.length) {
    throw new Error('Arm motion requires one incoming transition for every pose.');
  }
  if (trajectoryProfile === 'ruckig') {
    const segments = workspace.naturalization?.segments;
    const expectedSegmentIds = new Set([
      ...workspace.transitions.map((transition) => transition.id),
      ...(workspace.return_samples || []).map((sample) => sample.id),
      'return_to_start',
    ]);
    if (!Array.isArray(segments)
        || segments.length !== expectedSegmentIds.size
        || segments.some((segment) => (
          !expectedSegmentIds.has(segment.id)
          || !Array.isArray(segment.time_seconds)
          || !Array.isArray(segment.positions_rad)
          || segment.time_seconds.length < 2
          || segment.time_seconds.length !== segment.positions_rad.length
          || segment.positions_rad.some((sample) => !Array.isArray(sample)
            || sample.length !== G1_ARM_JOINT_NAMES.length + 1
            || sample.some((position) => !Number.isFinite(position)))
        ))) {
      throw new Error('Naturalized Ruckig trajectory samples are missing or invalid.');
    }
  }
  let previousTarget = DEFAULT_ARM_POSE_RAD;
  let previousWaistYawRad = 0;
  let previousFrameId = null;
  const keyframeIds = new Set();
  const transitionIds = new Set();
  for (const [index, frame] of workspace.keyframes.entries()) {
    if (typeof frame.id !== 'string' || !frame.id || keyframeIds.has(frame.id)
        || !hasValidJointPositions(frame.target_rad)) {
      throw new Error(`Keyframe ${index + 1} has invalid joint values.`);
    }
    if (frame.waist_yaw_rad !== undefined && !waistYawIsValid(frame.waist_yaw_rad)) {
      throw new Error(`Keyframe ${index + 1} waist yaw is outside the G1 joint limits.`);
    }
    const waistYawRad = frame.waist_yaw_rad ?? 0;
    if (!isG1ArmTargetCollisionFree(frame.target_rad, waistYawRad)) {
      throw new Error(`Keyframe ${index + 1} fails the arm self-collision and clearance check.`);
    }
    if (!isG1ArmTransitionCollisionFree(
      previousTarget,
      frame.target_rad,
      previousWaistYawRad,
      waistYawRad,
    )) {
      throw new Error(`Keyframe ${index + 1} transition passes through a self-collision.`);
    }
    keyframeIds.add(frame.id);
    if (!Number.isFinite(frame.hold_seconds) || frame.hold_seconds < 0 || frame.hold_seconds > 3600) {
      throw new Error(`Keyframe ${index + 1} hold must be between 0 and 3600 seconds.`);
    }
    const transition = workspace.transitions[index];
    if (!transition || typeof transition.id !== 'string' || !transition.id || transitionIds.has(transition.id)) {
      throw new Error(`Transition ${index + 1} has an invalid or duplicate ID.`);
    }
    transitionIds.add(transition.id);
    if (transition.from_keyframe_id !== previousFrameId || transition.to_keyframe_id !== frame.id) {
      throw new Error(`Transition ${index + 1} must connect the preceding pose to pose ${index + 1}.`);
    }
    if (!Number.isFinite(transition.duration_seconds)
        || transition.duration_seconds < 0 || transition.duration_seconds > 3600) {
      throw new Error(`Transition ${index + 1} duration must be between 0 and 3600 seconds.`);
    }
    const minimum = minimumArmTransitionSeconds(
      previousTarget,
      frame.target_rad,
      trajectoryProfile,
      previousWaistYawRad,
      waistYawRad,
    );
    if (transition.duration_seconds + 1e-9 < minimum) {
      throw new Error(`Transition ${index + 1} is too short; minimum is ${minimum.toFixed(2)} seconds.`);
    }
    previousTarget = frame.target_rad;
    previousWaistYawRad = waistYawRad;
    previousFrameId = frame.id;
  }
  const isGesture = motionType === 'gesture';
  const firstWaistYawRad = workspace.keyframes[0].waist_yaw_rad ?? 0;
  if (isGesture && !isG1ArmTransitionCollisionFree(
    previousTarget,
    workspace.keyframes[0].target_rad,
    previousWaistYawRad,
    firstWaistYawRad,
  )) {
    throw new Error('The gesture repeat transition passes through a self-collision.');
  }
  const returnSampleIds = new Set([...keyframeIds, ...transitionIds]);
  for (const [index, sample] of returnSamples.entries()) {
    if (typeof sample.id !== 'string' || !sample.id || returnSampleIds.has(sample.id)
        || !hasValidJointPositions(sample.target_rad)) {
      throw new Error(`Recorded return sample ${index + 1} has invalid joint values or ID.`);
    }
    if (sample.waist_yaw_rad !== undefined && !waistYawIsValid(sample.waist_yaw_rad)) {
      throw new Error(`Recorded return sample ${index + 1} waist yaw is outside the G1 joint limits.`);
    }
    const sampleWaistYawRad = sample.waist_yaw_rad ?? 0;
    if (!isG1ArmTargetCollisionFree(sample.target_rad, sampleWaistYawRad)
        || !isG1ArmTransitionCollisionFree(
          previousTarget,
          sample.target_rad,
          previousWaistYawRad,
          sampleWaistYawRad,
        )) {
      throw new Error(`Recorded return sample ${index + 1} fails the self-collision and clearance check.`);
    }
    if (!Number.isFinite(sample.transition_seconds)
        || sample.transition_seconds <= 0 || sample.transition_seconds > 3600) {
      throw new Error(`Recorded return sample ${index + 1} transition must be greater than 0 and no more than 3600 seconds.`);
    }
    const minimum = minimumArmTransitionSeconds(
      previousTarget,
      sample.target_rad,
      trajectoryProfile,
      previousWaistYawRad,
      sampleWaistYawRad,
    );
    if (sample.transition_seconds + 1e-9 < minimum) {
      throw new Error(`Recorded return sample ${index + 1} is too short; minimum is ${minimum.toFixed(2)} seconds.`);
    }
    returnSampleIds.add(sample.id);
    previousTarget = sample.target_rad;
    previousWaistYawRad = sampleWaistYawRad;
  }
  const returnWaistYawRad = workspaceUsesWaist(workspace) ? 0 : previousWaistYawRad;
  if (!isG1ArmTransitionCollisionFree(
    previousTarget,
    DEFAULT_ARM_POSE_RAD,
    previousWaistYawRad,
    returnWaistYawRad,
  )) {
    throw new Error('The return transition passes through a self-collision.');
  }
  const returnTransitionMinimum = minimumArmTransitionSeconds(
    previousTarget,
    DEFAULT_ARM_POSE_RAD,
    trajectoryProfile,
    previousWaistYawRad,
    returnWaistYawRad,
  );
  if (!Number.isFinite(workspace.return_transition_seconds)
      || workspace.return_transition_seconds < returnTransitionMinimum
      || workspace.return_transition_seconds > 3600) {
    throw new Error('Return transition must be between its safe minimum and 3600 seconds.');
  }
  if (!ARM_PREVIEW_SAMPLE_RATES_HZ.includes(workspace.preview_sample_hz)) {
    throw new Error('Arm preview sample density is unsupported.');
  }
  if (workspace.ending?.behavior !== 'release_in_final') {
    throw new Error('Arm motion ending behavior is unsupported.');
  }
  return workspace;
}

export function getArmMotionSafetyDiagnostics(workspace) {
  const keyframes = Array.isArray(workspace?.keyframes) ? workspace.keyframes : [];
  const motionType = workspace?.motion_type
    || (keyframes.length === 1 ? 'pose' : 'gesture');
  const diagnostics = keyframes.map((frame, index) => {
    const target = frame?.target_rad;
    const invalidJointIndexes = Array.from({ length: G1_ARM_JOINT_NAMES.length }, (_, jointIndex) => {
      const position = target?.[jointIndex];
      const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
      return !Array.isArray(target)
        || target.length !== G1_ARM_JOINT_NAMES.length
        || !Number.isFinite(position)
        || position < minimum
        || position > maximum
        ? jointIndex
        : -1;
    }).filter((jointIndex) => jointIndex >= 0);
    const waistYawRad = frame?.waist_yaw_rad ?? 0;
    if (frame?.waist_yaw_rad !== undefined && !waistYawIsValid(frame.waist_yaw_rad)) {
      invalidJointIndexes.push(10);
    }
    const previousTarget = index > 0
      ? keyframes[index - 1]?.target_rad
      : DEFAULT_ARM_POSE_RAD;
    const previousWaistYawRad = index > 0 ? keyframes[index - 1]?.waist_yaw_rad ?? 0 : 0;
    const canCheckTarget = Array.isArray(target)
      && target.length === G1_ARM_JOINT_NAMES.length
      && target.every(Number.isFinite);
    const canCheckTransition = canCheckTarget
      && Array.isArray(previousTarget)
      && previousTarget.length === G1_ARM_JOINT_NAMES.length
      && previousTarget.every(Number.isFinite);
    return {
      index,
      invalidJointIndexes,
      poseCollisionDetails: canCheckTarget
        ? getG1ArmTargetCollisionDetails(target, waistYawRad)
        : [],
      poseCollisionJointIndexes: canCheckTarget
        ? getG1ArmTargetCollisionJointIndexes(target, waistYawRad)
        : [],
      transitionCollisionDetails: canCheckTransition
        ? getG1ArmTransitionCollisionDetails(
          previousTarget,
          target,
          previousWaistYawRad,
          waistYawRad,
        )
        : [],
      transitionCollisionJointIndexes: canCheckTransition
        ? getG1ArmTransitionCollisionJointIndexes(
          previousTarget,
          target,
          previousWaistYawRad,
          waistYawRad,
        )
        : [],
      repeatCollisionJointIndexes: [],
      repeatCollisionDetails: [],
      returnCollisionJointIndexes: [],
      returnCollisionDetails: [],
    };
  });
  const canCheckGesture = motionType === 'gesture'
    && keyframes.length >= 2
    && diagnostics.every(({ invalidJointIndexes }) => invalidJointIndexes.length === 0);
  if (canCheckGesture) {
    const repeatCollisionDetails = getG1ArmTransitionCollisionDetails(
      keyframes.at(-1).target_rad,
      keyframes[0].target_rad,
      keyframes.at(-1).waist_yaw_rad ?? 0,
      keyframes[0].waist_yaw_rad ?? 0,
    );
    const repeatCollisionJointIndexes = getG1ArmTransitionCollisionJointIndexes(
      keyframes.at(-1).target_rad,
      keyframes[0].target_rad,
      keyframes.at(-1).waist_yaw_rad ?? 0,
      keyframes[0].waist_yaw_rad ?? 0,
    );
    if (repeatCollisionJointIndexes.length) {
      diagnostics[0].repeatCollisionJointIndexes = repeatCollisionJointIndexes;
      diagnostics.at(-1).repeatCollisionJointIndexes = repeatCollisionJointIndexes;
      diagnostics[0].repeatCollisionDetails = repeatCollisionDetails;
      diagnostics.at(-1).repeatCollisionDetails = repeatCollisionDetails;
    }
  }
  const returnSamples = Array.isArray(workspace?.return_samples) ? workspace.return_samples : [];
  const returnTarget = returnSamples.at(-1)?.target_rad || keyframes.at(-1)?.target_rad;
  const returnWaistYaw = returnSamples.at(-1)?.waist_yaw_rad
    ?? keyframes.at(-1)?.waist_yaw_rad
    ?? 0;
  if (
    keyframes.length
    && diagnostics.at(-1).invalidJointIndexes.length === 0
    && Array.isArray(returnTarget)
    && returnTarget.every(Number.isFinite)
  ) {
    let previousTarget = keyframes.at(-1).target_rad;
    let previousWaistYawRad = keyframes.at(-1).waist_yaw_rad ?? 0;
    const returnCollisions = [];
    const returnCollisionDetails = [];
    for (const [sampleIndex, sample] of returnSamples.entries()) {
      returnCollisionDetails.push(
        ...getG1ArmTargetCollisionDetails(sample.target_rad, sample.waist_yaw_rad ?? 0)
          .map((detail) => ({ ...detail, sample_index: sampleIndex + 1, stage: 'sample' })),
        ...getG1ArmTransitionCollisionDetails(
          previousTarget,
          sample.target_rad,
          previousWaistYawRad,
          sample.waist_yaw_rad ?? 0,
        ).map((detail) => ({ ...detail, sample_index: sampleIndex + 1, stage: 'transition' })),
      );
      returnCollisions.push(
        ...getG1ArmTargetCollisionJointIndexes(sample.target_rad, sample.waist_yaw_rad ?? 0),
        ...getG1ArmTransitionCollisionJointIndexes(
          previousTarget,
          sample.target_rad,
          previousWaistYawRad,
          sample.waist_yaw_rad ?? 0,
        ),
      );
      previousTarget = sample.target_rad;
      previousWaistYawRad = sample.waist_yaw_rad ?? 0;
    }
    returnCollisionDetails.push(
      ...getG1ArmTransitionCollisionDetails(
        returnTarget,
        DEFAULT_ARM_POSE_RAD,
        returnWaistYaw,
        workspaceUsesWaist(workspace) ? 0 : returnWaistYaw,
      ).map((detail) => ({ ...detail, stage: 'final-alignment' })),
    );
    returnCollisions.push(...getG1ArmTransitionCollisionJointIndexes(
      returnTarget,
      DEFAULT_ARM_POSE_RAD,
      returnWaistYaw,
      workspaceUsesWaist(workspace) ? 0 : returnWaistYaw,
    ));
    diagnostics.at(-1).returnCollisionJointIndexes = [...new Set(returnCollisions)];
    diagnostics.at(-1).returnCollisionDetails = returnCollisionDetails;
  }
  return diagnostics;
}

export function buildArmMotionFrames(workspace, { allowUnsafePreview = false } = {}) {
  if (!allowUnsafePreview) validateArmMotionWorkspace(workspace);
  const frames = [];
  let time = 0;
  let previousTarget = [...DEFAULT_ARM_POSE_RAD];
  let previousWaistYawRad = 0;
  const samplesPerSecond = workspace.preview_sample_hz;

  const hasWaist = workspaceUsesWaist(workspace);
  const appendTransition = (target, targetWaistYawRad, duration, keyframeId, transitionId, kind) => {
    const naturalizedSegment = workspace.trajectory_profile === 'ruckig'
      ? workspace.naturalization?.segments?.find((segment) => segment.id === transitionId)
      : null;
    if (naturalizedSegment) {
      naturalizedSegment.time_seconds.slice(1).forEach((elapsed, index) => {
        const positions = naturalizedSegment.positions_rad[index + 1];
        frames.push({
          time: Number((time + elapsed).toFixed(4)),
          joints_rad: positions.slice(0, G1_ARM_JOINT_NAMES.length),
          ...(hasWaist ? { waist_yaw_rad: positions[G1_ARM_JOINT_NAMES.length] } : {}),
          keyframe_id: keyframeId,
          transition_id: transitionId,
          kind,
          editable: index === naturalizedSegment.positions_rad.length - 2,
          is_keyframe: index === naturalizedSegment.positions_rad.length - 2,
        });
      });
      time += duration;
      previousTarget = [...target];
      previousWaistYawRad = targetWaistYawRad;
      return;
    }
    const steps = Math.max(1, Math.ceil(duration * samplesPerSecond));
    for (let step = 1; step <= steps; step += 1) {
      const progress = step / steps;
      const amount = interpolateProgress(progress, workspace.trajectory_profile || 'smoothstep');
      frames.push({
        time: Number((time + (duration * progress)).toFixed(4)),
        joints_rad: previousTarget.map((position, index) => (
          position + (target[index] - position) * amount
        )),
        ...(hasWaist ? {
          waist_yaw_rad: previousWaistYawRad
            + (targetWaistYawRad - previousWaistYawRad) * amount,
        } : {}),
        keyframe_id: keyframeId,
        transition_id: transitionId,
        kind,
        editable: step === steps,
        is_keyframe: step === steps,
      });
    }
    time += duration;
    previousTarget = [...target];
    previousWaistYawRad = targetWaistYawRad;
  };

  workspace.keyframes.forEach((keyframe, index) => {
    const transition = workspace.transitions[index];
    appendTransition(
      keyframe.target_rad,
      keyframe.waist_yaw_rad ?? 0,
      transition.duration_seconds,
      keyframe.id,
      transition.id,
      'transition',
    );
    if (keyframe.hold_seconds > 0) {
      frames.push({
        time: Number((time + keyframe.hold_seconds).toFixed(4)),
        joints_rad: [...keyframe.target_rad],
        ...(hasWaist ? { waist_yaw_rad: keyframe.waist_yaw_rad ?? 0 } : {}),
        keyframe_id: keyframe.id,
        kind: 'hold',
        hold_start_time_seconds: time,
      });
    }
    time += keyframe.hold_seconds;
  });

  const timeline = getArmMotionTimeline(workspace);
  for (const transition of timeline.return_transitions) {
    appendTransition(
      transition.target_rad,
      transition.waist_yaw_rad ?? 0,
      transition.duration_seconds,
      null,
      transition.id,
      'return',
    );
  }
  const returnTransition = timeline.return_transition;
  if (workspace.trajectory_profile === 'ruckig') {
    appendTransition(
      DEFAULT_ARM_POSE_RAD,
      0,
      returnTransition.duration_seconds,
      null,
      'return_to_start',
      'return',
    );
  } else {
    const steps = Math.max(1, Math.ceil(
      returnTransition.duration_seconds * samplesPerSecond,
    ));
    for (let step = 1; step <= steps; step += 1) {
      const progress = step / steps;
      const amount = interpolateProgress(progress, workspace.trajectory_profile || 'smoothstep');
      frames.push({
        time: Number((
          returnTransition.start_time_seconds
          + returnTransition.duration_seconds * progress
        ).toFixed(4)),
        joints_rad: previousTarget.map((position, index) => (
          position + (DEFAULT_ARM_POSE_RAD[index] - position) * amount
        )),
        ...(hasWaist ? { waist_yaw_rad: previousWaistYawRad * (1 - amount) } : {}),
        keyframe_id: null,
        transition_id: null,
        kind: 'return',
        editable: false,
        is_keyframe: false,
      });
    }
  }
  return frames;
}

export function promoteArmMotionFrame(workspace, frame) {
  if (!frame || !Array.isArray(frame.joints_rad) || !isValidTarget(frame.joints_rad)) {
    throw new Error('Only a valid generated arm frame can be promoted to a keyframe.');
  }
  if (workspace.keyframes.length >= ARM_MAX_KEYFRAMES) {
    throw new Error(`Arm motion cannot exceed ${ARM_MAX_KEYFRAMES} keyframes.`);
  }
  const targetIndex = workspace.keyframes.findIndex(({ id }) => id === frame.keyframe_id);
  let insertAt;
  let durations = workspace.transitions.map((transition) => transition.duration_seconds);
  let keyframes = workspace.keyframes.map((item) => ({ ...item, target_rad: [...item.target_rad] }));
  const trajectoryProfile = workspace.trajectory_profile || 'smoothstep';
  let targetDuration = Math.max(
    ARM_CONTROL_PERIOD_SECONDS,
    minimumArmTransitionSeconds(
      DEFAULT_ARM_POSE_RAD,
      frame.joints_rad,
      trajectoryProfile,
      0,
      frame.waist_yaw_rad ?? 0,
    ),
  );

  if (frame.kind === 'hold' && targetIndex >= 0) {
    insertAt = targetIndex + 1;
    const source = keyframes[targetIndex];
    const timeline = getArmMotionTimeline(workspace);
    const holdStart = timeline.keyframes[targetIndex].arrival_time_seconds;
    const elapsed = Number.isFinite(frame.time)
      ? Math.min(source.hold_seconds, Math.max(0, frame.time - holdStart))
      : source.hold_seconds / 2;
    const splitTime = Math.min(
      source.hold_seconds,
      Math.max(ARM_CONTROL_PERIOD_SECONDS, elapsed),
    );
    const remaining = source.hold_seconds - splitTime;
    keyframes[targetIndex] = {
      ...source,
      hold_seconds: Math.max(0, splitTime - ARM_CONTROL_PERIOD_SECONDS),
    };
    targetDuration = ARM_CONTROL_PERIOD_SECONDS;
    durations.splice(insertAt, 0, targetDuration);
    if (insertAt < keyframes.length) {
      keyframes.splice(insertAt, 0, {
        id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
        target_rad: [...frame.joints_rad],
        ...(Number.isFinite(frame.waist_yaw_rad) ? { waist_yaw_rad: frame.waist_yaw_rad } : {}),
        hold_seconds: remaining,
      });
    } else {
      keyframes.push({
        id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
        target_rad: [...frame.joints_rad],
        ...(Number.isFinite(frame.waist_yaw_rad) ? { waist_yaw_rad: frame.waist_yaw_rad } : {}),
        hold_seconds: remaining,
      });
    }
  } else {
    const transitionIndex = workspace.transitions.findIndex((transition) => (
      transition.id === frame.transition_id
    ));
    insertAt = transitionIndex >= 0
      ? transitionIndex
      : targetIndex < 0 ? keyframes.length : targetIndex + 1;
    const previous = insertAt === 0
      ? { target_rad: DEFAULT_ARM_POSE_RAD }
      : keyframes[insertAt - 1];
    const destination = keyframes[insertAt];
    const minimumIncoming = minimumArmTransitionSeconds(
      previous.target_rad,
      frame.joints_rad,
      trajectoryProfile,
      previous.waist_yaw_rad ?? 0,
      frame.waist_yaw_rad ?? 0,
    );
    const minimumOutgoing = destination
      ? minimumArmTransitionSeconds(
        frame.joints_rad,
        destination.target_rad,
        trajectoryProfile,
        frame.waist_yaw_rad ?? 0,
        destination.waist_yaw_rad ?? 0,
      )
      : 0;
    const originalDuration = durations[insertAt] ?? 0;
    if (transitionIndex >= 0 && Number.isFinite(frame.time)) {
      const timeline = getArmMotionTimeline(workspace);
      const transition = timeline.transitions[transitionIndex];
      const elapsed = frame.time - transition.start_time_seconds;
      targetDuration = Math.max(
        minimumIncoming,
        Math.min(
          workspace.transitions[transitionIndex].duration_seconds - minimumOutgoing,
          elapsed,
        ),
      );
    } else {
      targetDuration = Math.max(minimumIncoming, 0.02);
    }
    const newFrame = {
      id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
      target_rad: [...frame.joints_rad],
      ...(Number.isFinite(frame.waist_yaw_rad) ? { waist_yaw_rad: frame.waist_yaw_rad } : {}),
      hold_seconds: 1,
    };
    keyframes.splice(insertAt, 0, newFrame);
    durations.splice(insertAt, 0, targetDuration);
    if (insertAt + 1 < keyframes.length) {
      durations[insertAt + 1] = Math.max(minimumOutgoing, originalDuration - targetDuration);
    }
  }

  const keyframe = {
    ...keyframes[insertAt],
  };
  keyframes[insertAt] = keyframe;
  const next = {
    ...workspace,
    motion_type: 'gesture',
    keyframes,
    transitions: createTransitions(keyframes, durations),
    lifecycle: { test_status: 'untested', test_evidence: null, approved: false, published_command: null },
    editor: { ...workspace.editor, selected_keyframe_id: keyframe.id, is_playing: false },
  };
  return next;
}

export function createRobotTrajectoryTargets(
  workspace,
  { includeGestureRepeat = false } = {},
) {
  validateArmMotionWorkspace(workspace);
  const trajectoryProfile = workspace.trajectory_profile || 'smoothstep';
  const isGesture = (workspace.motion_type
    || (workspace.keyframes.length === 1 ? 'pose' : 'gesture')) === 'gesture';
  if (includeGestureRepeat && isGesture
      && workspace.keyframes.length + (workspace.return_samples || []).length + 2 > 130) {
    throw new Error('Gesture repeat exceeds the 130-target physical test limit.');
  }
  const targets = [];
  let previousTarget = [...DEFAULT_ARM_POSE_RAD];
  let previousWaistYawRad = 0;
  const hasWaist = workspaceUsesWaist(workspace);
  for (const [index, keyframe] of workspace.keyframes.entries()) {
    const minimum = minimumArmTransitionSeconds(
      previousTarget,
      keyframe.target_rad,
      trajectoryProfile,
      previousWaistYawRad,
      keyframe.waist_yaw_rad ?? 0,
    );
    const transition = workspace.transitions[index];
    if (transition.duration_seconds + 1e-9 < minimum) {
      throw new Error(`Keyframe ${keyframe.id} transition is below the safe minimum.`);
    }
    targets.push({
      target_rad: [...keyframe.target_rad],
      ...(hasWaist ? { waist_yaw_rad: keyframe.waist_yaw_rad ?? 0 } : {}),
      transition_seconds: transition.duration_seconds,
      hold_seconds: keyframe.hold_seconds,
      trajectory_profile: trajectoryProfile,
      keyframe_id: keyframe.id,
      transition_id: transition.id,
    });
    previousTarget = keyframe.target_rad;
    previousWaistYawRad = keyframe.waist_yaw_rad ?? 0;
  }
  if (
    includeGestureRepeat
    && isGesture
  ) {
    const firstKeyframe = workspace.keyframes[0];
    if (!isG1ArmTransitionCollisionFree(
      previousTarget,
      firstKeyframe.target_rad,
      previousWaistYawRad,
      firstKeyframe.waist_yaw_rad ?? 0,
    )) {
      throw new Error('The gesture repeat transition passes through a self-collision.');
    }
    targets.push({
      target_rad: [...firstKeyframe.target_rad],
      ...(hasWaist ? { waist_yaw_rad: firstKeyframe.waist_yaw_rad ?? 0 } : {}),
      transition_seconds: defaultArmTransitionSeconds(
        previousTarget,
        firstKeyframe.target_rad,
        trajectoryProfile,
        previousWaistYawRad,
        firstKeyframe.waist_yaw_rad ?? 0,
      ),
      hold_seconds: 0,
      keyframe_id: firstKeyframe.id,
      transition_id: null,
      kind: 'repeat',
    });
  }
  for (const sample of workspace.return_samples || []) {
    const minimum = minimumArmTransitionSeconds(
      previousTarget,
      sample.target_rad,
      trajectoryProfile,
      previousWaistYawRad,
      sample.waist_yaw_rad ?? 0,
    );
    if (sample.transition_seconds + 1e-9 < minimum) {
      throw new Error(`Recorded return sample ${sample.id} is below the safe minimum.`);
    }
    targets.push({
      target_rad: [...sample.target_rad],
      ...(hasWaist ? { waist_yaw_rad: sample.waist_yaw_rad ?? 0 } : {}),
      transition_seconds: sample.transition_seconds,
      trajectory_profile: trajectoryProfile,
      hold_seconds: 0,
      keyframe_id: null,
      transition_id: sample.id,
      kind: 'return',
    });
    previousTarget = sample.target_rad;
    previousWaistYawRad = sample.waist_yaw_rad ?? 0;
  }
  const returnTransitionMinimum = minimumArmTransitionSeconds(
    previousTarget,
    DEFAULT_ARM_POSE_RAD,
    trajectoryProfile,
    previousWaistYawRad,
    hasWaist ? 0 : previousWaistYawRad,
  );
  if (workspace.return_transition_seconds + 1e-9 < returnTransitionMinimum) {
    throw new Error('Final return transition is below the safe minimum.');
  }
  targets.push({
    target_rad: [...DEFAULT_ARM_POSE_RAD],
    ...(hasWaist ? { waist_yaw_rad: 0 } : {}),
    transition_seconds: workspace.return_transition_seconds,
    trajectory_profile: trajectoryProfile,
    hold_seconds: 0,
    keyframe_id: null,
    transition_id: null,
    kind: 'return',
  });
  return {
    target_rate_hz: ARM_SDK_TARGET_RATE_HZ,
    trajectory_profile: trajectoryProfile,
    ending_behavior: workspace.ending.behavior,
    targets,
  };
}
