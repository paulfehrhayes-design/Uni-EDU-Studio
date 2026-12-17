import { G1_MODEL_INFO } from './g1ModelRuntime.js';
import {
  G1_NOMINAL_STEP_METERS,
  G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_FAST_WALK_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_FAST_STEP_SPEED_METERS_PER_SECOND,
  G1_FAST_STEP_STARTUP_DISTANCE_LOSS_METERS,
  G1_ESTIMATED_SIDESTEP_LEFT_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_SIDESTEP_RIGHT_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_SLOW_WALK_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_STEP_WALK_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_TURN_RATE_RAD_PER_SECOND,
  G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND,
  LEGACY_ARM_ACTIONS_THAT_HOLD,
  parseG1Program,
} from './g1Commands.js';
import { getG1GaitEnvelope, getG1GaitJointTargets } from './g1Gait.js';
import {
  ARM_SDK_TARGET_RATE_HZ,
  armMotionInterpolationProgress,
  armMotionPlaybackTransitionSeconds,
  defaultArmTransitionSeconds,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
} from './g1ArmTrajectory.js';
import recordedMotions from '../../g1-recorded-motions.json' with { type: 'json' };

const ARM_JOINTS = G1_ARM_JOINT_NAMES;
const ANIMATED_ARM_JOINTS = ARM_JOINTS;
const RADIANS_TO_DEGREES = 180 / Math.PI;
const LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS = 20;
const LEGACY_RECORDED_MOTIONS_BY_COMMAND = new Map(
  recordedMotions.recordings
    .filter((recording) => recording.controller_version === 'legacy')
    .map((recording) => [recording.command.replace(/\r/g, '').trim(), recording]),
);

const RECORDED_START_POSE = recordedMotions.recordings.find(
  (recording) => recording.controller_version === 'legacy',
);
const DEFAULT_ARM_POSE = Object.fromEntries(ARM_JOINTS.map((joint, index) => [
  joint,
  DEFAULT_ARM_POSE_RAD[index] * RADIANS_TO_DEGREES,
]));

export const G1_EDU_23_ENV = {
  robotType: G1_MODEL_INFO.robotType,
  source: G1_MODEL_INFO.source,
  sourceFile: G1_MODEL_INFO.sourceFile,
  jointCount: G1_MODEL_INFO.jointCount,
  scene: {
    width: 220,
    height: 220,
    scale: 1.5,
    originX: 110,
    originY: 110,
  },
  initialPose: {
    x: 0,
    y: 0,
    heading: 0,
    torsoPitch: 0,
    torsoRoll: 0,
  },
  joints: G1_MODEL_INFO.joints,
  motionTemplates: {
    walkForward: {
      label: 'Walk forward',
      speed: G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND,
      description: 'Forward locomotion',
    },
    walkBackward: {
      label: 'Walk backward',
      speed: -G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND,
      description: 'Backward locomotion',
    },
    turnLeft: {
      label: 'Turn left',
      turnRate: G1_ESTIMATED_TURN_RATE_RAD_PER_SECOND,
      description: 'Left rotation',
    },
    turnRight: {
      label: 'Turn right',
      turnRate: -G1_ESTIMATED_TURN_RATE_RAD_PER_SECOND,
      description: 'Right rotation',
    },
    stop: { label: 'Stop', description: 'Stop all movement' },
    standUp: { label: 'Stand up', description: 'Return to neutral standing pose' },
  },
  defaultObstacles: [
    { id: 'block-1', type: 'box', label: 'Box', color: '#60a5fa', x: 26, y: 18, radius: 12 },
    { id: 'block-2', type: 'sphere', label: 'Sphere', color: '#cbd5e1', x: -18, y: -10, radius: 14 },
    { id: 'block-3', type: 'terrain', label: 'Terrain', color: '#86efac', x: 8, y: -26, radius: 10 },
  ],
  challengeLayouts: {
    'simple-path': {
      label: 'Simple path',
      goal: { x: 30, y: 28, radius: 10 },
      obstacles: [
        { id: 'wall-1', type: 'wall', label: 'Wall', color: '#f59e0b', x: 12, y: -12, radius: 9 },
      ],
    },
    'avoid-blocks': {
      label: 'Avoid blocks',
      goal: { x: 38, y: -24, radius: 10 },
      obstacles: [
        { id: 'block-a', x: 20, y: 0, radius: 12 },
        { id: 'block-b', x: -8, y: -18, radius: 11 },
        { id: 'block-c', x: 10, y: 22, radius: 9 },
      ],
    },
    'loop-mission': {
      label: 'Loop mission',
      goal: { x: -28, y: 20, radius: 12 },
      obstacles: [
        { id: 'loop-1', x: -12, y: 4, radius: 10 },
        { id: 'loop-2', x: 18, y: -8, radius: 10 },
      ],
    },
  },
};

export const SIMULATOR_MODES = {
  'kid-preview': {
    label: 'Kid preview',
    description: 'Simple motion preview for student coding',
  },
  'advanced-physics': {
    label: 'Advanced physics',
    description: 'Obstacle-aware preview with motion templates',
  },
};

export const G1_MOTION_TEMPLATES = [
  {
    id: 'slow-forward-1s',
    label: 'Slow forward 1s',
    code: `robot.slowwalktime(1)\n`,
  },
  {
    id: 'forward-2s',
    label: 'Forward 2s',
    code: `robot.walktime(2)\n`,
  },
  {
    id: 'backward-1s',
    label: 'Backward 1s',
    code: `robot.backwardtime(1)\n`,
  },
  {
    id: 'sidestep-left',
    label: 'Sidestep left',
    code: `robot.sidestep("left", 1)\n`,
  },
  {
    id: 'sidestep-right',
    label: 'Sidestep right',
    code: `robot.sidestep("right", 1)\n`,
  },
  {
    id: 'turn-left-90',
    label: 'Turn left 90 deg',
    code: `robot.turn("left", 90)\n`,
  },
  {
    id: 'turn-around',
    label: 'Turn around',
    code: `robot.turn("left", 180)\n`,
  },
  {
    id: 'square-path',
    label: 'Square path',
    code: `for _ in range(4):\n    robot.walk(2)\n    robot.turn("left", 90)\n`,
  },
  {
    id: 'stand-up',
    label: 'Stand up',
    code: `robot.stand()\n`,
  },
];

function createInitialJointState() {
  const joints = Object.fromEntries(
    G1_EDU_23_ENV.joints.map((joint) => [joint, 0]),
  );
  Object.assign(joints, DEFAULT_ARM_POSE);
  return joints;
}

export const createEmptyG1Edu23State = () => ({
  x: 0,
  y: 0,
  heading: 0,
  torsoPitch: 0,
  torsoRoll: 0,
  status: 'Ready',
  path: [{ x: 0, y: 0 }],
  actions: [{ label: 'Idle', summary: 'No movement commands yet.' }],
  collisions: 0,
  blocked: false,
  goalReached: false,
  goal: null,
  timeline: [],
  joints: createInitialJointState(),
});

function normalizeAngle(angle) {
  return (((angle % 360) + 360) % 360);
}

function normalizeTurnDelta(angle) {
  const normalized = normalizeAngle(angle);
  return normalized > 180 ? normalized - 360 : normalized;
}

export function normalizePlannerMotionSegment(from = { x: 0, y: 0 }, to = { x: 0, y: 0 }, currentHeading = 0) {
  const dx = Number(to.x ?? 0) - Number(from.x ?? 0);
  const dy = Number(to.y ?? 0) - Number(from.y ?? 0);
  const distanceMeters = Math.hypot(dx, dy);
  const targetHeading = (Math.atan2(dy, dx) * 180) / Math.PI;
  const relativeHeading = normalizeTurnDelta(targetHeading - currentHeading);
  const shouldWalkBackward = Math.abs(relativeHeading) > 150;
  const turnDelta = shouldWalkBackward
    ? (relativeHeading > 0 ? relativeHeading - 180 : relativeHeading + 180)
    : relativeHeading;
  const stepCount = Number.isFinite(distanceMeters) && distanceMeters > 0.05
    ? Math.max(1, Math.round(distanceMeters / 4))
    : 0;

  return {
    dx,
    dy,
    distanceMeters,
    targetHeading: Number(normalizeAngle(targetHeading || 0).toFixed(2)),
    relativeHeading: Number(relativeHeading.toFixed(2)),
    turnDelta: Number(turnDelta.toFixed(2)),
    stepCount,
    shouldWalkBackward,
    direction: distanceMeters > 0.05 ? (shouldWalkBackward ? 'backward' : 'forward') : 'stop',
  };
}

export function clampScenePoint(x, y, gridSize = 20) {
  const halfSize = Number(gridSize) > 0 ? Number(gridSize) / 2 : 10;
  const safeX = Number.isFinite(Number(x)) ? Number(x) : 0;
  const safeY = Number.isFinite(Number(y)) ? Number(y) : 0;

  return {
    x: Math.max(-halfSize, Math.min(halfSize, safeX)),
    y: Math.max(-halfSize, Math.min(halfSize, safeY)),
  };
}

export function derivePlannerWaypointsFromCode(code = '') {
  if (!code || !code.trim()) return [];

  const commandMatches = [...code.matchAll(/robot\.(moveTo|walkForward|walkBackward|walkSidewaysLeft|walkSidewaysRight|turnLeft|turnRight|turn)\(([^)]*)\)/g)];
  if (!commandMatches.length) return [];

  let x = 0;
  let y = 0;
  let heading = 0;
  const points = [{ id: 'planner-0', x, y }];

  commandMatches.forEach((match) => {
    const [, methodName, argsRaw = ''] = match;
    const numeric = Number((argsRaw.match(/-?\d*\.?\d+/) || ['0'])[0]);
    const amount = Number.isFinite(numeric) ? numeric : 0;

        if (methodName === 'moveTo') {
          const [targetX, targetY] = argsRaw.split(',').map(Number);
          if (Number.isFinite(targetX) && Number.isFinite(targetY)) {
            x = targetX;
            y = targetY;
          }
        } else if (methodName === 'walkForward' || methodName === 'walkBackward') {
      const stepDistance = methodName === 'walkBackward' ? -amount : amount;
      x += Math.cos((heading * Math.PI) / 180) * stepDistance;
      y += Math.sin((heading * Math.PI) / 180) * stepDistance;
    }

    if (methodName === 'walkSidewaysLeft' || methodName === 'walkSidewaysRight') {
      const direction = methodName === 'walkSidewaysLeft' ? 1 : -1;
      const sidewaysHeading = heading + (direction > 0 ? 90 : -90);
      x += Math.cos((sidewaysHeading * Math.PI) / 180) * amount;
      y += Math.sin((sidewaysHeading * Math.PI) / 180) * amount;
    }

    if (methodName === 'turnLeft' || methodName === 'turnRight') {
      heading += methodName === 'turnLeft' ? amount : -amount;
    }

    if (methodName === 'turn') {
      const turnArgs = argsRaw.match(/"([^"]+)"\s*,\s*(\d+(?:\.\d+)?)/) || argsRaw.match(/'([^']+)'\s*,\s*(\d+(?:\.\d+)?)/);
      if (turnArgs) {
        const direction = (turnArgs[1] || 'left').toLowerCase();
        const turnAmount = Number(turnArgs[2] || 0);
        heading += direction === 'right' ? -turnAmount : turnAmount;
      }
    }

    points.push({ id: `planner-${points.length}`, x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) });
  });

  return points;
}

export function buildPlannerMotionCommands(waypoints = []) {
  if (!Array.isArray(waypoints) || waypoints.length < 2) {
    return ['robot.stand()'];
  }

  const commands = ['robot.stand()'];
  let previous = G1_EDU_23_ENV.initialPose;
  let heading = previous.heading;

  waypoints.forEach((waypoint) => {
    const x = Number(waypoint.x);
    const y = Number(waypoint.y);
    if (!Number.isFinite(x) || !Number.isFinite(y)) return;
    const deltaX = x - previous.x;
    const deltaY = y - previous.y;
    const distance = Math.hypot(deltaX, deltaY);
    if (distance <= 0.01) return;

    const targetHeading = (Math.atan2(deltaY, deltaX) * 180) / Math.PI;
    const turnDelta = normalizeTurnDelta(targetHeading - heading);
    if (Math.abs(turnDelta) >= 5) {
      commands.push(`robot.turn("${turnDelta > 0 ? 'left' : 'right'}", ${Math.abs(turnDelta).toFixed(2)})`);
    }
    let remainingSeconds = distance / G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND;
    while (remainingSeconds > 0.001) {
      const segmentSeconds = Math.min(10, remainingSeconds);
      commands.push(`robot.walktime(${segmentSeconds.toFixed(3)})`);
      remainingSeconds -= segmentSeconds;
    }
    heading = targetHeading;
    previous = { x, y };
  });

  commands.push('robot.stand()');
  return commands;
}

function isBlockedByObstacle(x, y, obstacles = []) {
  if (!obstacles.length) return false;
  return obstacles.some((obstacle) => {
    const dx = x - obstacle.x;
    const dy = y - obstacle.y;
    return Math.hypot(dx, dy) < obstacle.radius + 7;
  });
}

export function buildLegacyG1SimulationFrames(pythonCode, options = {}) {
  const {
    mode = 'kid-preview',
    obstacles = G1_EDU_23_ENV.defaultObstacles,
    challenge = null,
    sharedMotions = [],
  } = options;

  if (!pythonCode || !pythonCode.trim()) {
    return [{
      ...createEmptyG1Edu23State(),
      blocked: false,
      collisions: 0,
      goal: challenge?.goal || null,
    }];
  }

  const normalized = pythonCode.replace(/\r/g, '');
  let programNodes;
  let commandMatches = [];
  try {
    programNodes = parseG1Program(normalized);
  } catch (error) {
    if (/gesture is still active|intentionally held/.test(error.message)) {
      return [{
        ...createEmptyG1Edu23State(),
        status: 'Invalid arm sequence',
        actions: [{ label: 'Gesture conflict', summary: error.message }],
        blocked: false,
        collisions: 0,
        goal: challenge?.goal || null,
      }];
    }
    if (/^\s*(?:if|elif|else)\b/m.test(normalized)) {
      return [{
        ...createEmptyG1Edu23State(),
        status: 'Invalid distance condition',
        actions: [{ label: 'Condition not simulated', summary: error.message }],
        blocked: false,
        collisions: 0,
        goal: challenge?.goal || null,
      }];
    }
    commandMatches = [
      ...normalized.matchAll(/robot\.(\w+)\(([^)]*)\)/g),
      ...normalized.matchAll(/sport_client\.Move\(([^)]*)\)/g),
      ...normalized.matchAll(/sport_client\.StopMove\(\)/g),
      ...normalized.matchAll(/sport_client\.Squat2StandUp\(\)/g),
    ].sort((a, b) => (a.index ?? 0) - (b.index ?? 0));
  }

  const countProgramCommands = (nodes) => nodes.reduce((total, node) => {
    if (node.type === 'command') return total + 1;
    if (node.type === 'boolean_assignment') return total;
    if (node.type === 'repeat') return total + node.times * countProgramCommands(node.body);
    if (node.type === 'concurrent') {
      return total + node.branches.reduce((count, branch) => count + countProgramCommands(branch), 0);
    }
    return total + Math.max(countProgramCommands(node.then), countProgramCommands(node.else));
  }, 0);
  if (programNodes ? countProgramCommands(programNodes) === 0 : !commandMatches.length) {
    return [{
      ...createEmptyG1Edu23State(),
      status: 'Idle',
      actions: [{ label: 'No G1 motion blocks', summary: 'Add a move, turn, or stand-up block to preview the robot.' }],
      blocked: false,
      collisions: 0,
      goal: challenge?.goal || null,
    }];
  }

  const frames = [];
  let x = 0;
  let y = 0;
  let heading = 0;
  let torsoPitch = 0;
  let torsoRoll = 0;
  const path = [{ x, y }];
  const actions = [];
  const timeline = [];
  const jointState = createInitialJointState();
  let collisionCount = 0;
  let gaitPhase = 0;
  let gaitWeight = 0;
  let elapsedSeconds = 0;
  let pendingLegacyArmReturn = null;
  let concurrentPoseHoldSeconds = null;
  let concurrentGestureDurationSeconds = null;
  const poseTargets = {};

  const addFrame = (isInitial = false) => {
    const finalGoal = challenge?.goal || null;
    const goalReached = !!finalGoal && Math.hypot(x - finalGoal.x, y - finalGoal.y) <= (finalGoal.radius || 8);
    const blocked = mode === 'advanced-physics' && collisionCount > 0;
    Object.assign(
      jointState,
      getG1GaitJointTargets(gaitPhase * Math.PI * 2, isInitial ? 0 : gaitWeight, torsoPitch, torsoRoll),
    );
    if (isInitial) Object.assign(jointState, DEFAULT_ARM_POSE);
    Object.entries(poseTargets).forEach(([name, value]) => {
      const jointName = name.replace(/_knee_pitch(?:_joint)?$/, '_knee_joint');
      jointState[jointName.endsWith('_joint') ? jointName : `${jointName}_joint`] = value;
    });
    if (pendingLegacyArmReturn && elapsedSeconds >= pendingLegacyArmReturn.deadline) {
      if (!pendingLegacyArmReturn.started) {
        const releaseAction = {
          label: 'Release Arm',
          summary: 'Return arms to the down pose after the gesture.',
        };
        actions.push(releaseAction);
        timeline.push(releaseAction);
        pendingLegacyArmReturn.starts = Object.fromEntries(
          ANIMATED_ARM_JOINTS.map((joint) => [joint, jointState[joint] || 0]),
        );
        pendingLegacyArmReturn.started = true;
      }
      const progress = Math.min(
        1,
        (elapsedSeconds - pendingLegacyArmReturn.deadline) / 0.8,
      );
      ANIMATED_ARM_JOINTS.forEach((joint) => {
        jointState[joint] = progress === 1
          ? 0
          : pendingLegacyArmReturn.starts[joint] * (1 - progress);
      });
      if (progress === 1) {
        ANIMATED_ARM_JOINTS.forEach((joint) => { delete poseTargets[joint]; });
        pendingLegacyArmReturn = null;
      }
    }

    frames.push({
      x: Number(x.toFixed(3)),
      y: Number(y.toFixed(3)),
      heading: Number(normalizeAngle(heading).toFixed(2)),
      torsoPitch: Number(torsoPitch.toFixed(2)),
      torsoRoll: Number(torsoRoll.toFixed(2)),
      status: goalReached ? 'Goal reached' : blocked ? 'Blocked' : 'Preview',
      path: [...path],
      actions: actions.length ? [...actions] : [{ label: 'Idle', summary: 'Ready for a motion block.' }],
      collisions: collisionCount,
      blocked,
      goalReached,
      goal: finalGoal,
      timeline: [...timeline],
      joints: { ...jointState },
      mode,
      time: elapsedSeconds,
    });
  };

  const animateRecordedArmMotion = (recording, holdsFinalPose = false) => {
    const startTime = elapsedSeconds;
    const label = recording.name;
    const summary = `Measured legacy SDK motion · ${recording.frames.length} samples`;
    actions.push({ label, summary });
    timeline.push({ label, summary });
    const armJointIndices = recording.joint_names
      .map((jointName, index) => ({ jointName, index }))
      .filter(({ jointName }) => ARM_JOINTS.includes(jointName));

    recording.frames.forEach((sample) => {
      elapsedSeconds = startTime + sample.time_s;
      armJointIndices.forEach(({ jointName, index }) => {
        poseTargets[jointName] = sample.positions_rad[index] * RADIANS_TO_DEGREES;
      });
      addFrame();
    });
    if (holdsFinalPose) {
      pendingLegacyArmReturn = {
        deadline: elapsedSeconds + LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS,
        starts: null,
        started: false,
      };
    }
  };

  const clearLegPoseTargets = () => {
    [
      'left_hip_pitch', 'right_hip_pitch', 'left_hip_roll', 'right_hip_roll',
      'left_hip_yaw', 'right_hip_yaw', 'left_knee_pitch', 'right_knee_pitch',
      'left_ankle_pitch', 'right_ankle_pitch', 'left_ankle_roll', 'right_ankle_roll',
    ].forEach((joint) => { delete poseTargets[joint]; });
  };

  addFrame(true);

  const walkThrough = (distance, direction, label, summary, durationSeconds) => {
    const normalizedDirection = direction === 0 ? 0 : (direction > 0 ? 1 : -1);
    const radians = (heading * Math.PI) / 180;
    const travelDistance = Math.abs(distance);
    const frameCount = Math.max(10, Math.ceil(travelDistance * 16));
    const segmentDuration = Number.isFinite(durationSeconds) ? Math.max(0, durationSeconds) : frameCount / 30;
    const stepScale = travelDistance / frameCount;
    const stepX = Math.cos(radians) * stepScale * normalizedDirection;
    const stepY = Math.sin(radians) * stepScale * normalizedDirection;
    clearLegPoseTargets();
    actions.push({ label, summary });
    timeline.push({ label, summary });

    for (let index = 0; index < frameCount; index += 1) {
      elapsedSeconds += segmentDuration / frameCount;
      x += stepX;
      y += stepY;
      gaitPhase += stepScale / (2 * G1_NOMINAL_STEP_METERS);
      gaitWeight = getG1GaitEnvelope((index + 1) / frameCount);
      torsoPitch = Math.sin(gaitPhase * Math.PI) * (normalizedDirection >= 0 ? 8 : -8);
      path.push({ x: Number(x.toFixed(3)), y: Number(y.toFixed(3)) });
      addFrame();
    }

    torsoPitch = 0;
    gaitWeight = 0;
    addFrame();
  };

  const animateAction = (frameCount, update, label, summary, durationSeconds = frameCount / 30) => {
    actions.push({ label, summary });
    timeline.push({ label, summary });
    for (let index = 1; index <= frameCount; index += 1) {
      elapsedSeconds += durationSeconds / frameCount;
      update(index / frameCount);
      addFrame();
    }
  };

  const animateTurn = (deltaDegrees, frameCount, label, summary, durationSeconds) => {
    clearLegPoseTargets();
    const startingHeading = heading;
    const startingGaitPhase = gaitPhase;
    animateAction(frameCount, (progress) => {
      heading = startingHeading + deltaDegrees * progress;
      torsoRoll = Math.sin(progress * Math.PI) * Math.sign(deltaDegrees) * 8;
      gaitPhase = startingGaitPhase + (Math.abs(deltaDegrees) / 90) * progress;
      gaitWeight = getG1GaitEnvelope(progress);
    }, label, summary, durationSeconds);
    torsoRoll = 0;
    gaitWeight = 0;
    addFrame();
  };

  const animateArmTargets = (
    targets,
    label,
    summary,
    durationSeconds = 0.8,
    frameCount = 24,
    trajectoryProfile = 'smoothstep',
  ) => {
    const joints = Object.keys(targets);
    const starts = Object.fromEntries(joints.map((joint) => [
      joint,
      poseTargets[joint] ?? jointState[joint] ?? 0,
    ]));
    animateAction(frameCount, (progress) => {
      joints.forEach((joint) => {
        const end = targets[joint] ?? 0;
        const amount = armMotionInterpolationProgress(progress, trajectoryProfile);
        poseTargets[joint] = starts[joint] + (end - starts[joint]) * amount;
      });
    }, label, summary, durationSeconds);
  };

  const animatePublishedArmMotion = (
    motion,
    {
      speedRadS = null,
      holdSecondsOverride = null,
      runForSeconds = null,
      finishAfterSeconds = null,
      repeatCount = null,
      poseWhileSeconds = null,
      returnToDefault = false,
    } = {},
  ) => {
    const workspace = motion?.arm_workspace;
    if (!workspace || !Array.isArray(workspace.keyframes)) {
      throw new Error(`Shared motion "${motion?.name || 'unknown'}" has no published Legacy arm trajectory to preview.`);
    }
    const transitions = Array.isArray(workspace.transitions)
      ? workspace.transitions
      : workspace.keyframes.map((frame) => ({ duration_seconds: frame.transition_seconds }));
    const usesRecordedTiming = workspace.trajectory_profile === 'recorded_linear'
      && Boolean(workspace.source_recording);
    const transitionDurations = workspace.keyframes.map((frame, index) => {
      const from = index === 0
        ? DEFAULT_ARM_POSE_RAD
        : workspace.keyframes[index - 1].target_rad;
      const fromWaistYawRad = index === 0
        ? 0
        : workspace.keyframes[index - 1].waist_yaw_rad ?? 0;
      const toWaistYawRad = frame.waist_yaw_rad ?? 0;
      const maximumJointDelta = Math.max(
        ...frame.target_rad.map((position, jointIndex) => Math.abs(position - from[jointIndex])),
        Math.abs(toWaistYawRad - fromWaistYawRad),
      );
      return armMotionPlaybackTransitionSeconds(
        transitions[index].duration_seconds,
        maximumJointDelta,
        speedRadS,
        usesRecordedTiming,
        workspace.trajectory_profile,
      );
    });
    const returnSamples = Array.isArray(workspace.return_samples) ? workspace.return_samples : [];
    const hasWaist = workspace.keyframes.some((frame) => Number.isFinite(frame.waist_yaw_rad))
      || returnSamples.some((sample) => Number.isFinite(sample.waist_yaw_rad));
    let returnFromTarget = workspace.keyframes.at(-1)?.target_rad || DEFAULT_ARM_POSE_RAD;
    let returnFromWaistYawRad = workspace.keyframes.at(-1)?.waist_yaw_rad ?? 0;
    const returnSampleDurations = returnSamples.map((sample) => {
      const sampleWaistYawRad = sample.waist_yaw_rad ?? 0;
      const maximumJointDelta = Math.max(
        ...sample.target_rad.map((position, jointIndex) => (
          Math.abs(position - returnFromTarget[jointIndex])
        )),
        Math.abs(sampleWaistYawRad - returnFromWaistYawRad),
      );
      const duration = armMotionPlaybackTransitionSeconds(
        sample.transition_seconds,
        maximumJointDelta,
        speedRadS,
        usesRecordedTiming,
        workspace.trajectory_profile,
      );
      returnFromTarget = sample.target_rad;
      returnFromWaistYawRad = sampleWaistYawRad;
      return duration;
    });
    const cycleDuration = workspace.keyframes.reduce(
      (total, frame, index) => total
        + transitionDurations[index]
        + frame.hold_seconds,
      0,
    );
    const plannedDuration = runForSeconds
      ?? finishAfterSeconds
      ?? cycleDuration * (repeatCount ?? 1);
    const sampleScale = Math.min(
      1,
      3000 / Math.max(1, (plannedDuration + cycleDuration) * 30),
    );
    let elapsed = 0;
    let previousTarget = [...DEFAULT_ARM_POSE_RAD];
    let previousWaistYawRad = 0;
    const animateTransition = (target, seconds, label, waistYawRad = 0) => {
      const jointTargets = Object.fromEntries(ANIMATED_ARM_JOINTS.map((joint, index) => [
        joint,
        target[index] * RADIANS_TO_DEGREES,
      ]));
      if (hasWaist) jointTargets.waist_yaw_joint = waistYawRad * RADIANS_TO_DEGREES;
      const frameCount = Math.max(1, Math.ceil(seconds * 30 * sampleScale));
      animateArmTargets(
        jointTargets,
        label,
        returnToDefault
          ? 'Previewing the same approved Legacy target sequence used by the physical motion; return to relaxed default.'
          : 'Previewing the same approved Legacy target sequence used by the physical motion.',
        seconds,
        frameCount,
        workspace.trajectory_profile,
      );
    };
    const holdPose = (seconds, label) => {
      if (seconds <= 0) return;
      const frameCount = Math.max(1, Math.ceil(seconds * 30 * sampleScale));
      animateAction(
        frameCount,
        () => {},
        'Hold arm pose',
        `${label} • ${seconds.toFixed(1)} seconds`,
        seconds,
      );
    };

    let cycleCount = 0;
    let lastCycleCompleted = true;
    while (
      (repeatCount === null || cycleCount < repeatCount)
      && !(finishAfterSeconds !== null && elapsed >= finishAfterSeconds)
      && !(runForSeconds !== null && elapsed >= runForSeconds)
    ) {
      let cycleCompleted = true;
      for (const [index, frame] of workspace.keyframes.entries()) {
        const target = frame.target_rad;
        const transitionSeconds = transitionDurations[index];
        if (runForSeconds !== null && elapsed >= runForSeconds) {
          cycleCompleted = false;
          break;
        }
        if (runForSeconds !== null && elapsed + transitionSeconds > runForSeconds) {
          const partial = (runForSeconds - elapsed) / transitionSeconds;
          const amount = armMotionInterpolationProgress(partial, workspace.trajectory_profile);
          const partialTarget = previousTarget.map((position, jointIndex) => (
            position + (target[jointIndex] - position) * amount
          ));
          const targetWaistYawRad = frame.waist_yaw_rad ?? previousWaistYawRad;
          const partialWaistYawRad = previousWaistYawRad
            + (targetWaistYawRad - previousWaistYawRad) * amount;
          animateTransition(
            partialTarget,
            runForSeconds - elapsed,
            `${motion.name} · partial gesture`,
            partialWaistYawRad,
          );
          previousTarget = partialTarget;
          previousWaistYawRad = partialWaistYawRad;
          elapsed = runForSeconds;
          cycleCompleted = false;
          break;
        }
        animateTransition(
          target,
          transitionSeconds,
          `${motion.name} · pose ${index + 1}`,
          frame.waist_yaw_rad ?? previousWaistYawRad,
        );
        previousTarget = [...target];
        previousWaistYawRad = frame.waist_yaw_rad ?? 0;
        elapsed += transitionSeconds;
        const frameHoldSeconds = poseWhileSeconds ?? holdSecondsOverride ?? frame.hold_seconds;
        const remainingRunSeconds = runForSeconds === null
          ? frameHoldSeconds
          : Math.max(0, Math.min(frameHoldSeconds, runForSeconds - elapsed));
        holdPose(remainingRunSeconds, `${motion.name} pose ${index + 1}`);
        elapsed += remainingRunSeconds;
        if (runForSeconds !== null && elapsed >= runForSeconds) {
          cycleCompleted = false;
          break;
        }
      }
      lastCycleCompleted = cycleCompleted;
      cycleCount += 1;
      const repeats = runForSeconds !== null
        || finishAfterSeconds !== null
        || (repeatCount !== null && cycleCount < repeatCount);
      if (!repeats || !cycleCompleted) break;
      if (cycleCount >= 1000) {
        const remainingSeconds = Math.max(0, plannedDuration - elapsed);
        if (remainingSeconds > 0) {
          const compressedSeconds = finishAfterSeconds === null
            ? remainingSeconds
            : Math.ceil(remainingSeconds / Math.max(cycleDuration, 1 / ARM_SDK_TARGET_RATE_HZ))
              * Math.max(cycleDuration, 1 / ARM_SDK_TARGET_RATE_HZ);
          animateAction(
            1,
            () => {},
            `${motion.name} · compressed repeat`,
            'Repeated gesture cycles are time-compressed in this preview.',
            compressedSeconds,
          );
          elapsed += compressedSeconds;
        }
        break;
      }
    }
    if (lastCycleCompleted) {
      returnSamples.forEach((sample, index) => {
        animateTransition(
          sample.target_rad,
          returnSampleDurations[index],
          `${motion.name} · recorded release`,
          sample.waist_yaw_rad ?? previousWaistYawRad,
        );
        previousTarget = [...sample.target_rad];
        previousWaistYawRad = sample.waist_yaw_rad ?? 0;
      });
    }
    if (returnToDefault) {
      const returnDelta = Math.max(
        ...previousTarget.map((position, index) => Math.abs(position - DEFAULT_ARM_POSE_RAD[index])),
        Math.abs(previousWaistYawRad),
      );
      const plannedReturnSeconds = workspace.return_transition_seconds
        ?? defaultArmTransitionSeconds(
          previousTarget,
          DEFAULT_ARM_POSE_RAD,
          workspace.trajectory_profile,
          previousWaistYawRad,
          0,
        );
      const returnSeconds = armMotionPlaybackTransitionSeconds(
        plannedReturnSeconds,
        returnDelta,
        speedRadS,
        usesRecordedTiming,
        workspace.trajectory_profile,
      );
      animateTransition(
        DEFAULT_ARM_POSE_RAD,
        returnSeconds,
        `${motion.name} · return to relaxed default`,
        0,
      );
    }
  };

  const executeCommand = (match) => {
    const rawCommand = match[0];
    if (rawCommand.startsWith('sport_client.Move')) {
      const rawArgs = (match[1] || '').split(',').map((part) => part.trim());
      const vx = Number(rawArgs[0] ?? 0);
      const vz = Number(rawArgs[2] ?? 0);
      const distance = Math.hypot(vx, vz) * 2;
      const radians = (heading * Math.PI) / 180;
      const nextX = x + Math.cos(radians) * (vx * 2);
      const nextY = y + Math.sin(radians) * (vx * 2);

      if (mode === 'advanced-physics' && isBlockedByObstacle(nextX, nextY, obstacles)) {
        collisionCount += 1;
        actions.push({ label: 'Obstacle detected', summary: `Blocked before reaching ${nextX.toFixed(1)}, ${nextY.toFixed(1)}` });
        timeline.push({ label: 'Block hit', summary: 'Robot avoided a barrier' });
        x = Number(nextX.toFixed(2));
        y = Number(nextY.toFixed(2));
        path.push({ x, y });
        addFrame();
        return;
      }

      if (Math.abs(vx) > 0.001) {
        walkThrough(vx * 2, vx > 0 ? 1 : -1, vx > 0 ? 'Walk forward' : 'Walk backward', `${Math.abs(vx).toFixed(2)} m`);
      }

      if (Math.abs(vz) > 0.001) {
        const turnDegrees = Math.sign(vz) * distance * 0.7;
        animateTurn(turnDegrees, 12, vz > 0 ? 'Turn left' : 'Turn right', `${Math.abs(turnDegrees).toFixed(0)}°`);
      }

      if (Math.abs(vx) <= 0.001) {
        path.push({ x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) });
        addFrame();
      }
      return;
    }

    if (rawCommand === 'sport_client.StopMove()') {
      actions.push({ label: 'Stop', summary: 'Robot stops movement.' });
      timeline.push({ label: 'Stop', summary: 'Movement stopped' });
      path.push({ x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) });
      animateAction(6, () => {
        torsoPitch *= 0.8;
        torsoRoll *= 0.8;
      }, 'Stop', 'Movement stopped');
      return;
    }

    if (rawCommand === 'sport_client.Squat2StandUp()') {
      torsoPitch = 0;
      torsoRoll = 0;
      actions.push({ label: 'Stand up', summary: 'Return to neutral standing stance.' });
      timeline.push({ label: 'Stand up', summary: 'Ready again' });
      path.push({ x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) });
      animateAction(12, (progress) => {
        torsoPitch = 12 * (1 - progress);
      }, 'Stand up', 'Return to neutral standing stance.');
      return;
    }
    const methodName = match[1];
    const argsRaw = match[2] || '';
    const firstNumber = Number((argsRaw.match(/-?\d*\.?\d+/) || ['0'])[0]);

    if (methodName === 'shared_motion') {
      const motionId = argsRaw.trim().replace(/^(['"])(.*)\1$/, '$2');
      const motion = sharedMotions.find((candidate) => candidate.id === motionId);
      if (!motion) {
        throw new Error(`Shared motion "${motionId}" is not available in the approved motion library.`);
      }
      animatePublishedArmMotion(motion);
      return;
    }

    if (methodName === 'moveTo') {
      const [targetX, targetY] = argsRaw.split(',').map(Number);
      if (!Number.isFinite(targetX) || !Number.isFinite(targetY)) return;

      const deltaX = targetX - x;
      const deltaY = targetY - y;
      const distance = Math.hypot(deltaX, deltaY);
      if (distance > 0.01) {
        const startHeading = heading;
        const targetHeading = (Math.atan2(deltaY, deltaX) * 180) / Math.PI;
        const turnDelta = normalizeTurnDelta(targetHeading - startHeading);
        if (Math.abs(turnDelta) > 0.05) {
          animateTurn(
            turnDelta,
            14,
            turnDelta > 0 ? 'Turn Left' : 'Turn Right',
            `${Math.abs(turnDelta).toFixed(1)}°`,
          );
        }

        walkThrough(distance, 1, 'Follow waypoint path', `${distance.toFixed(2)} m`);
      }

      x = Number(targetX.toFixed(2));
      y = Number(targetY.toFixed(2));
      if (path.length) path[path.length - 1] = { x, y };
      else path.push({ x, y });
      addFrame();
      return;
    }

    if (methodName === 'walkForward' || methodName === 'walkForwardSteps') {
      const stepCount = Math.max(1, firstNumber || 1);
      const stride = G1_NOMINAL_STEP_METERS * stepCount;
      walkThrough(stride, 1, 'Walk Forward', `${stepCount.toFixed(1)} steps`);
    }

    if (methodName === 'walkBackward' || methodName === 'walkBackwardSteps') {
      const stepCount = Math.max(1, firstNumber || 1);
      const stride = G1_NOMINAL_STEP_METERS * stepCount;
      walkThrough(-stride, -1, 'Walk Back', `${stepCount.toFixed(1)} steps`);
    }

    if (methodName === 'walkSidewaysLeft' || methodName === 'walkSidewaysLeftSteps') {
      const stepCount = Math.max(1, firstNumber || 1);
      const stride = 0.3 * stepCount;
      const previousHeading = heading;
      heading += 90;
      walkThrough(stride, 1, 'Walk Sideways Left', `${stepCount.toFixed(1)} steps`);
      heading = previousHeading;
      addFrame();
    }

    if (methodName === 'walkSidewaysRight' || methodName === 'walkSidewaysRightSteps') {
      const stepCount = Math.max(1, firstNumber || 1);
      const stride = 0.3 * stepCount;
      const previousHeading = heading;
      heading -= 90;
      walkThrough(stride, 1, 'Walk Sideways Right', `${stepCount.toFixed(1)} steps`);
      heading = previousHeading;
      addFrame();
    }

    if (['squat_to_stand', 'lie_to_stand', 'stand_to_squat'].includes(methodName)) {
      const isSquatting = methodName === 'stand_to_squat';
      const isLying = methodName === 'lie_to_stand';
      const startPose = isSquatting
        ? { torso: 0, hip: 0, knee: 8, ankle: 0 }
        : isLying
        ? { torso: 70, hip: -20, knee: 8, ankle: -5 }
          : { torso: 16, hip: 45, knee: 105, ankle: -50 };
      const label = methodName === 'squat_to_stand'
        ? 'Squat to stand'
        : methodName === 'lie_to_stand' ? 'Lie to stand' : 'Stand to squat';
      const target = isSquatting
        ? { torso: 16, hip: 45, knee: 105, ankle: -50 }
        : { torso: 0, hip: 0, knee: 8, ankle: 0 };

      poseTargets.left_hip_pitch = startPose.hip;
      poseTargets.right_hip_pitch = startPose.hip;
      poseTargets.left_knee_pitch = startPose.knee;
      poseTargets.right_knee_pitch = startPose.knee;
      poseTargets.left_ankle_pitch = startPose.ankle;
      poseTargets.right_ankle_pitch = startPose.ankle;
      torsoPitch = startPose.torso;
      animateAction(20, (progress) => {
        torsoPitch = startPose.torso + (target.torso - startPose.torso) * progress;
        poseTargets.left_hip_pitch = startPose.hip + (target.hip - startPose.hip) * progress;
        poseTargets.right_hip_pitch = poseTargets.left_hip_pitch;
        poseTargets.left_knee_pitch = startPose.knee + (target.knee - startPose.knee) * progress;
        poseTargets.right_knee_pitch = poseTargets.left_knee_pitch;
        poseTargets.left_ankle_pitch = startPose.ankle + (target.ankle - startPose.ankle) * progress;
        poseTargets.right_ankle_pitch = poseTargets.left_ankle_pitch;
      }, label, 'Approximate posture transition', 1);

      if (!isSquatting) {
        torsoPitch = 0;
        ['left_hip_pitch', 'right_hip_pitch', 'left_knee_pitch', 'right_knee_pitch', 'left_ankle_pitch', 'right_ankle_pitch']
          .forEach((joint) => delete poseTargets[joint]);
      }
    }

    if (methodName === 'walk' || methodName === 'backward' || methodName === 'walktime' || methodName === 'backwardtime' ||
      methodName === 'slowwalk' || methodName === 'slowwalktime' || methodName === 'fastwalk' || methodName === 'fastwalktime') {
      const isTime = methodName.endsWith('time');
      const isBackward = methodName === 'backward' || methodName === 'backwardtime';
      const speed = methodName.startsWith('slow')
        ? G1_ESTIMATED_SLOW_WALK_SPEED_METERS_PER_SECOND
        : methodName.startsWith('fast')
          ? G1_ESTIMATED_FAST_WALK_SPEED_METERS_PER_SECOND
          : isBackward
            ? G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND
            : isTime
              ? G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND
              : G1_ESTIMATED_STEP_WALK_SPEED_METERS_PER_SECOND;
      const duration = isTime
        ? firstNumber
        : methodName === 'fastwalk'
          ? (firstNumber * G1_NOMINAL_STEP_METERS + G1_FAST_STEP_STARTUP_DISTANCE_LOSS_METERS)
            / G1_ESTIMATED_FAST_STEP_SPEED_METERS_PER_SECOND
          : firstNumber * G1_NOMINAL_STEP_METERS / speed;
      const distance = isTime ? duration * speed : firstNumber * G1_NOMINAL_STEP_METERS;
      const summary = isTime ? `${duration.toFixed(2)} seconds` : `${firstNumber.toFixed(1)} steps`;
      walkThrough(
        distance,
        isBackward ? -1 : 1,
        isBackward ? 'Walk backward' : methodName.startsWith('slow') ? 'Slow walk' : methodName.startsWith('fast') ? 'Fast walk' : 'Walk forward',
        summary,
        duration,
      );
    }

    if (methodName === 'sidestep') {
      const side = /["']right["']/i.test(argsRaw) ? -90 : 90;
      const stepCountMatch = argsRaw.match(/,\s*(\d+)/);
      const stepCount = stepCountMatch ? Number(stepCountMatch[1]) : 1;
      const lateralSpeed = side > 0
        ? G1_ESTIMATED_SIDESTEP_LEFT_SPEED_METERS_PER_SECOND
        : G1_ESTIMATED_SIDESTEP_RIGHT_SPEED_METERS_PER_SECOND;
      const previousHeading = heading;
      heading += side;
      const sidestepDistance = G1_NOMINAL_STEP_METERS * stepCount;
      const sidestepDuration = sidestepDistance / lateralSpeed;
      walkThrough(
        sidestepDistance,
        1,
        'Sidestep',
        `${side > 0 ? 'Left' : 'Right'} • ${stepCount} ${stepCount === 1 ? 'step' : 'steps'}`,
        sidestepDuration,
      );
      heading = previousHeading;
    }

    if (methodName === 'turn' || methodName === 'turn_around_180') {
      const directionMatch = argsRaw.match(/["'](left|right)["']/i);
      const amountMatch = argsRaw.match(/,\s*(-?\d*\.?\d+)/);
      const amount = methodName === 'turn_around_180'
        ? 180
        : amountMatch ? Number(amountMatch[1]) : 90;
      const delta = methodName === 'turn_around_180' || directionMatch?.[1].toLowerCase() !== 'right'
        ? amount
        : -amount;
      animateTurn(
        delta,
        Math.max(10, Math.ceil(Math.abs(amount) / 6)),
        delta > 0 ? 'Turn Left' : 'Turn Right',
        `${Math.abs(amount)}°`,
        Math.abs((amount * Math.PI / 180) / G1_ESTIMATED_TURN_RATE_RAD_PER_SECOND),
      );
    }

    if (methodName === 'turnLeft') {
      const amount = firstNumber || 90;
      animateTurn(
        amount,
        Math.max(10, Math.ceil(Math.abs(amount) / 6)),
        'Turn Left',
        `${amount}°`,
        Math.abs((amount * Math.PI / 180) / G1_ESTIMATED_TURN_RATE_RAD_PER_SECOND),
      );
    }

    if (methodName === 'turnRight') {
      const amount = firstNumber || 90;
      animateTurn(
        -amount,
        Math.max(10, Math.ceil(Math.abs(amount) / 6)),
        'Turn Right',
        `${amount}°`,
        Math.abs((amount * Math.PI / 180) / G1_ESTIMATED_TURN_RATE_RAD_PER_SECOND),
      );
    }

    if (methodName === 'wait' || methodName === 'waitSeconds') {
      const duration = firstNumber || 0.5;
      animateAction(
        Math.max(1, Math.ceil(duration * 30)),
        () => {},
        'Wait',
        `${duration}s`,
        duration,
      );
    }

    if (methodName === 'stand') {
      const startingPitch = torsoPitch;
      animateAction(12, (progress) => {
        torsoPitch = startingPitch * (1 - progress);
        torsoRoll *= 1 - progress;
      }, 'Stand', 'Robot stands upright.');
      torsoPitch = 0;
      torsoRoll = 0;
      Object.keys(poseTargets).forEach((joint) => { poseTargets[joint] = 0; });
    }

    if (methodName === 'arm_action' || methodName === 'hold_arm') {
      const action = argsRaw.split(',')[0].trim().replace(/^["']|["']$/g, '').toLowerCase();
      const event = {
        label: `Arm preset: ${action || 'unknown'}`,
        summary: 'No measured Legacy recording is available for this command; the simulator leaves arm joints unchanged.',
      };
      actions.push(event);
      timeline.push(event);
      addFrame();
      return;
    }

    if (methodName === 'stop') {
      actions.push({ label: 'Stop', summary: 'Robot stops movement.' });
      timeline.push({ label: 'Stop', summary: 'Movement stopped' });
    }

    if (methodName === 'raiseLeftKnee' || methodName === 'raiseRightKnee') {
      const side = methodName === 'raiseLeftKnee' ? 'left' : 'right';
      animateAction(14, (progress) => {
        poseTargets[`${side}_hip_pitch`] = -25 * progress;
        poseTargets[`${side}_knee_pitch`] = 8 + 65 * progress;
        poseTargets[`${side}_ankle_pitch`] = -20 * progress;
      }, methodName === 'raiseLeftKnee' ? 'Raise left knee' : 'Raise right knee', 'leg pose');
    }

    if (methodName.startsWith('knee')) {
      const side = methodName === 'kneeleft' ? 'left' : 'right';
      animateAction(14, (progress) => {
        poseTargets[`${side}_hip_pitch`] = -25 * progress;
        poseTargets[`${side}_knee_pitch`] = 8 + 65 * progress;
        poseTargets[`${side}_ankle_pitch`] = -20 * progress;
      }, `Raise ${side} knee`, 'leg pose');
    }

    const normalizedMethod = methodName.toLowerCase();
    if (normalizedMethod.startsWith('kick')) {
      const side = normalizedMethod.includes('right') ? 'right' : 'left';
      const rawLevel = argsRaw.match(/["'](high|mid|low)["']/i)?.[1]?.toLowerCase();
      const requestedDegrees = Number((argsRaw.match(/-?\d*\.?\d+/) || [90])[0]);
      const amount = rawLevel ? ({ low: 30, mid: 60, high: 90 })[rawLevel] : requestedDegrees;
      animateAction(16, (progress) => {
        const kick = amount * progress;
        poseTargets[`${side}_hip_pitch`] = kick * 0.45;
        poseTargets[`${side}_knee_pitch`] = 10 + kick;
        poseTargets[`${side}_ankle_pitch`] = -kick * 0.35;
      }, normalizedMethod.replace(/degrees$/, ''), `${amount}°`);
    }

    if (methodName === 'raiseLeftLeg' || methodName === 'raiseRightLeg' || methodName === 'kick') {
      const side = methodName === 'raiseRightLeg' ? 'right' : 'left';
      animateAction(18, (progress) => {
        const kick = Math.sin(progress * Math.PI) * 55;
        poseTargets[`${side}_hip_pitch`] = kick * 0.45;
        poseTargets[`${side}_knee_pitch`] = 10 + kick;
        poseTargets[`${side}_ankle_pitch`] = -kick * 0.35;
      }, side === 'left' ? 'Kick left' : 'Kick right', 'leg gesture');
    }

    path.push({ x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) });
    addFrame();
  };

  const closestObstacleDistance = (sector) => {
    const radians = (heading * Math.PI) / 180;
    const maxRangeMeters = 40;
    const direction = sector === 'rear' ? -1 : 1;
    let closestDistance = maxRangeMeters;
    obstacles.forEach((obstacle) => {
      const dx = Number(obstacle.x) - x;
      const dy = Number(obstacle.y) - y;
      const forward = direction * (dx * Math.cos(radians) + dy * Math.sin(radians));
      const lateral = direction * (-dx * Math.sin(radians) + dy * Math.cos(radians));
      if (forward <= 0 || Math.abs(Math.atan2(lateral, forward)) > Math.PI / 6) return;
      const radius = Number.isFinite(Number(obstacle.radius)) ? Math.max(0, Number(obstacle.radius)) : 0;
      closestDistance = Math.min(closestDistance, Math.max(0, Math.hypot(forward, lateral) - radius));
    });
    return closestDistance;
  };
  const booleanVariables = new Map();

  const captureSimulatorState = () => ({
    x,
    y,
    heading,
    torsoPitch,
    torsoRoll,
    path: [...path],
    actions: [...actions],
    timeline: [...timeline],
    jointState: { ...jointState },
    collisionCount,
    gaitPhase,
    gaitWeight,
    elapsedSeconds,
    pendingLegacyArmReturn: pendingLegacyArmReturn
      ? {
        ...pendingLegacyArmReturn,
        starts: pendingLegacyArmReturn.starts ? { ...pendingLegacyArmReturn.starts } : null,
      }
      : null,
    poseTargets: { ...poseTargets },
    booleanVariables: new Map(booleanVariables),
  });

  const replaceObject = (target, source) => {
    Object.keys(target).forEach((key) => { delete target[key]; });
    Object.assign(target, source);
  };

  const restoreSimulatorState = (state) => {
    x = state.x;
    y = state.y;
    heading = state.heading;
    torsoPitch = state.torsoPitch;
    torsoRoll = state.torsoRoll;
    path.splice(0, path.length, ...state.path);
    actions.splice(0, actions.length, ...state.actions);
    timeline.splice(0, timeline.length, ...state.timeline);
    replaceObject(jointState, state.jointState);
    collisionCount = state.collisionCount;
    gaitPhase = state.gaitPhase;
    gaitWeight = state.gaitWeight;
    elapsedSeconds = state.elapsedSeconds;
    pendingLegacyArmReturn = state.pendingLegacyArmReturn
      ? {
        ...state.pendingLegacyArmReturn,
        starts: state.pendingLegacyArmReturn.starts
          ? { ...state.pendingLegacyArmReturn.starts }
          : null,
      }
      : null;
    replaceObject(poseTargets, state.poseTargets);
    booleanVariables.clear();
    state.booleanVariables.forEach((value, name) => booleanVariables.set(name, value));
  };

  const getCommandResources = (node) => {
    if (node.type !== 'command') return [];
    if (node.method === 'shared_motion') {
      return sharedMotions.some((motion) => motion.id === node.values[0]) ? ['arm'] : [];
    }
    if ([
      'pose', 'gesture', 'gesture_for', 'gesture_for_finish',
      'gesture_while_stop', 'gesture_while_finish', 'pose_while',
    ].includes(node.method)) return ['arm'];
    if ([
      'walk', 'walktime', 'backward', 'backwardtime', 'sidestep',
      'slowwalk', 'slowwalktime', 'fastwalk', 'fastwalktime',
      'turn', 'turn_around_180',
    ].includes(node.method)) return ['locomotion'];
    if (['arm_action', 'hold_arm', 'arm_motion'].includes(node.method)) return ['arm'];
    return [];
  };

  const executeConcurrent = (node, sharedMotionStack) => {
    const summary = {
      label: 'Concurrent robot actions',
      summary: `${node.branches.map((branch) => branch.map(({ code }) => code).join('; ')).join(' while ')}; the next command waits for both sequences.`,
    };
    actions.push(summary);
    timeline.push(summary);
    addFrame();
    const startState = captureSimulatorState();
    const baseFrameCount = frames.length;

    const captureBranch = (action) => {
      try {
        executeNodes(action, sharedMotionStack);
      } catch (error) {
        frames.splice(baseFrameCount);
        restoreSimulatorState(startState);
        throw error;
      }
      const branchFrames = frames.slice(baseFrameCount);
      const state = captureSimulatorState();
      frames.splice(baseFrameCount);
      restoreSimulatorState(startState);
      return {
        frames: [frames[baseFrameCount - 1], ...branchFrames],
        state,
      };
    };

    const poseWhileIndex = node.branches.findIndex((branch) => branch[0]?.method === 'pose_while');
    let branches;
    const concurrentGestureIndex = node.branches.findIndex((branch) => (
      ['gesture_while_stop', 'gesture_while_finish'].includes(branch[0]?.method)
    ));
    if (poseWhileIndex >= 0) {
      const otherIndex = poseWhileIndex === 0 ? 1 : 0;
      branches = [];
      branches[otherIndex] = captureBranch(node.branches[otherIndex]);
      concurrentPoseHoldSeconds = Math.max(
        0,
        branches[otherIndex].state.elapsedSeconds - startState.elapsedSeconds,
      );
      branches[poseWhileIndex] = captureBranch(node.branches[poseWhileIndex]);
      concurrentPoseHoldSeconds = null;
    } else if (concurrentGestureIndex >= 0) {
      const otherIndex = concurrentGestureIndex === 0 ? 1 : 0;
      branches = [];
      branches[otherIndex] = captureBranch(node.branches[otherIndex]);
      concurrentGestureDurationSeconds = Math.max(
        0,
        branches[otherIndex].state.elapsedSeconds - startState.elapsedSeconds,
      );
      branches[concurrentGestureIndex] = captureBranch(node.branches[concurrentGestureIndex]);
      concurrentGestureDurationSeconds = null;
    } else {
      branches = node.branches.map(captureBranch);
    }
    const finalTime = Math.max(...branches.map((branch) => branch.state.elapsedSeconds));
    branches.forEach((branch) => {
      if (branch.state.elapsedSeconds >= finalTime) return;
      restoreSimulatorState(branch.state);
      const frameStart = frames.length;
      while (elapsedSeconds < finalTime) {
        elapsedSeconds = Math.min(finalTime, elapsedSeconds + 1 / 30);
        addFrame();
      }
      branch.frames.push(...frames.slice(frameStart));
      frames.splice(frameStart);
      branch.state = captureSimulatorState();
      restoreSimulatorState(startState);
    });

    const resourceSets = node.branches.map((branch) => new Set(
      branch.flatMap((action) => getCommandResources(action)),
    ));
    const locomotionIndex = resourceSets.findIndex((resources) => resources.has('locomotion'));
    const armIndex = resourceSets.findIndex((resources) => resources.has('arm'));
    const baseIndex = locomotionIndex >= 0 ? locomotionIndex : armIndex >= 0 ? armIndex : 0;
    const getFrameAt = (branch, time) => {
      let selected = branch.frames[0];
      for (const candidate of branch.frames) {
        if (candidate.time > time) break;
        selected = candidate;
      }
      return selected;
    };
    const eventKey = (event) => `${event.label}\n${event.summary}`;
    const mergeEvents = (...eventLists) => [...new Map(
      eventLists.flat().map((event) => [eventKey(event), event]),
    ).values()];
    const sampleTimes = [...new Set([
      ...branches.flatMap((branch) => branch.frames.map((frame) => Number(frame.time.toFixed(3)))),
      finalTime,
    ])].filter((time) => time > startState.elapsedSeconds).sort((left, right) => left - right);

    const mergedFrames = sampleTimes.map((time) => {
      const branchFrames = branches.map((branch) => getFrameAt(branch, time));
      const baseFrame = branchFrames[baseIndex];
      const armFrame = armIndex >= 0 ? branchFrames[armIndex] : baseFrame;
      const joints = { ...baseFrame.joints };
      if (armIndex >= 0) {
        ARM_JOINTS.forEach((joint) => {
          if (armFrame.joints[joint] !== undefined) joints[joint] = armFrame.joints[joint];
        });
      }
      return {
        ...baseFrame,
        joints,
        time,
        actions: mergeEvents(...branchFrames.map((frame) => frame.actions)),
        timeline: mergeEvents(...branchFrames.map((frame) => frame.timeline)),
      };
    });
    frames.push(...mergedFrames);

    const baseState = branches[baseIndex].state;
    restoreSimulatorState(baseState);
    if (armIndex >= 0 && armIndex !== baseIndex) {
      const armState = branches[armIndex].state;
      ARM_JOINTS.forEach((joint) => {
        jointState[joint] = armState.jointState[joint];
        if (armState.poseTargets[joint] !== undefined) poseTargets[joint] = armState.poseTargets[joint];
        else delete poseTargets[joint];
      });
      pendingLegacyArmReturn = armState.pendingLegacyArmReturn
        ? {
          ...armState.pendingLegacyArmReturn,
          starts: armState.pendingLegacyArmReturn.starts
            ? { ...armState.pendingLegacyArmReturn.starts }
            : null,
        }
        : null;
    }
    const finalFrame = mergedFrames.at(-1);
    if (finalFrame) {
      x = finalFrame.x;
      y = finalFrame.y;
      heading = finalFrame.heading;
      torsoPitch = finalFrame.torsoPitch;
      torsoRoll = finalFrame.torsoRoll;
      path.splice(0, path.length, ...finalFrame.path);
      replaceObject(jointState, finalFrame.joints);
      actions.splice(0, actions.length, ...finalFrame.actions);
      timeline.splice(0, timeline.length, ...finalFrame.timeline);
      collisionCount = finalFrame.collisions;
    }
    elapsedSeconds = finalTime;
  };

  const executeNodes = (nodes, sharedMotionStack = []) => {
    for (let index = 0; index < nodes.length; index += 1) {
      const node = nodes[index];
      if (node.type === 'command') {
        if ([
          'arm_motion', 'pose', 'gesture', 'gesture_for', 'gesture_for_finish',
          'gesture_while_stop', 'gesture_while_finish', 'pose_while',
        ].includes(node.method)) {
          const workspaceId = node.values[0];
          const motion = sharedMotions.find((candidate) => (
            candidate.controller_version === 'legacy'
            && candidate.arm_workspace?.id === workspaceId
          ));
          if (!motion) {
            throw new Error(`Approved arm motion "${workspaceId}" is not available in the approved motion library.`);
          }
          const repeatsGesture = [
            'gesture_for', 'gesture_for_finish', 'gesture_while_stop', 'gesture_while_finish',
          ].includes(node.method) || (node.method === 'gesture' && node.values[1] > 1);
          if (repeatsGesture && motion.arm_workspace.gesture_repeat_ready !== true) {
            throw new Error('This gesture must be physically retested with its repeating cycle before timed or concurrent playback.');
          }
          const options = {
            speedRadS: node.method === 'arm_motion'
              ? null
              : node.values.at(-1),
            returnToDefault: node.method !== 'arm_motion',
            ...(node.method === 'gesture' ? { repeatCount: node.values[1] } : {}),
            ...(node.method === 'pose' ? { holdSecondsOverride: node.values[1] } : {}),
            ...(node.method === 'gesture_for' || node.method === 'gesture_while_stop'
              ? {
                runForSeconds: node.method === 'gesture_for'
                  ? node.values[1]
                  : concurrentGestureDurationSeconds ?? 0,
              }
              : {}),
            ...(node.method === 'gesture_for_finish' || node.method === 'gesture_while_finish'
              ? {
                finishAfterSeconds: node.method === 'gesture_for_finish'
                  ? node.values[1]
                  : concurrentGestureDurationSeconds ?? 0,
              }
              : {}),
            ...(node.method === 'pose_while'
              ? { poseWhileSeconds: concurrentPoseHoldSeconds ?? 0 }
              : {}),
          };
          animatePublishedArmMotion(motion, options);
          continue;
        }
        if (node.method === 'shared_motion') {
          const motionId = node.values[0];
          if (sharedMotionStack.includes(motionId)) {
            throw new Error(`Shared motion cycle detected at "${motionId}".`);
          }
          const motion = sharedMotions.find((candidate) => candidate.id === motionId);
          if (!motion) {
            throw new Error(`Shared motion "${motionId}" is not available in the approved motion library.`);
          }
          if (motion.arm_workspace) {
            animatePublishedArmMotion(motion);
          } else {
            executeNodes(parseG1Program(motion.code), [...sharedMotionStack, motionId]);
          }
          continue;
        }
        if (node.method === 'say') {
          const event = { label: 'Speak', summary: `Preview speech: ${node.values[0]}` };
          actions.push(event);
          timeline.push(event);
          addFrame();
          continue;
        }
        if (node.method === 'arm_action') {
          const action = node.values[0];
          if (action === 'release arm') pendingLegacyArmReturn = null;
          const nextNode = nodes[index + 1];
          const pairedRecording = nextNode?.type === 'command' && nextNode.method === 'arm_action'
            ? LEGACY_RECORDED_MOTIONS_BY_COMMAND.get(`${node.code}\n${nextNode.code}`)
            : null;
          if (pairedRecording) {
            animateRecordedArmMotion(pairedRecording);
            index += 1;
            continue;
          }
          const recording = LEGACY_RECORDED_MOTIONS_BY_COMMAND.get(node.code);
          if (recording) {
            animateRecordedArmMotion(recording, LEGACY_ARM_ACTIONS_THAT_HOLD.has(action));
            continue;
          }
        }
        const openingParenthesis = node.code.indexOf('(');
        executeCommand([node.code, node.method, node.code.slice(openingParenthesis + 1, -1)]);
        continue;
      }
      if (node.type === 'boolean_assignment') {
        booleanVariables.set(node.name, node.value);
        actions.push({ label: 'Set Boolean variable', summary: `${node.name} = ${node.value}` });
        timeline.push({ label: 'Set Boolean variable', summary: `${node.name} = ${node.value}` });
        addFrame();
        continue;
      }
      if (node.type === 'repeat') {
        for (let iteration = 0; iteration < node.times; iteration += 1) {
          executeNodes(node.body, sharedMotionStack);
        }
        continue;
      }
      if (node.type === 'concurrent') {
        executeConcurrent(node, sharedMotionStack);
        continue;
      }
      let selectedThen;
      let summary;
      if (typeof node.value === 'boolean') {
        selectedThen = node.value;
        summary = `${node.code} → ${selectedThen ? 'then' : 'else'}`;
      } else if (node.variable) {
        if (!booleanVariables.has(node.variable)) {
          throw new Error(`Boolean variable '${node.variable}' was not assigned before simulation.`);
        }
        selectedThen = booleanVariables.get(node.variable);
        summary = `${node.variable} is ${selectedThen} → ${selectedThen ? 'then' : 'else'}`;
      } else {
        const sector = node.sensor === 'rear_distance_m' ? 'rear' : 'forward';
        const distance = closestObstacleDistance(sector);
        const operators = {
          '<': (left, right) => left < right,
          '<=': (left, right) => left <= right,
          '>': (left, right) => left > right,
          '>=': (left, right) => left >= right,
          '==': (left, right) => left === right,
          '!=': (left, right) => left !== right,
        };
        selectedThen = operators[node.operator](distance, node.threshold);
        const side = sector === 'rear' ? 'rear' : 'forward';
        summary = `Nearest ${side} obstacle: ${distance.toFixed(2)} m ${node.operator} ${node.threshold} m → ${selectedThen ? 'then' : 'else'}`;
      }
      const label = node.variable || typeof node.value === 'boolean'
        ? 'Boolean condition'
        : 'Distance condition';
      actions.push({ label, summary });
      timeline.push({ label, summary });
      addFrame();
      executeNodes(selectedThen ? node.then : node.else, sharedMotionStack);
    }
  };

  addFrame(true);
  if (programNodes) executeNodes(programNodes);
  else commandMatches.forEach(executeCommand);

  if (pendingLegacyArmReturn) {
    const releaseCompletion = pendingLegacyArmReturn.deadline + 0.8;
    while (elapsedSeconds < releaseCompletion) {
      elapsedSeconds = Math.min(releaseCompletion, elapsedSeconds + 1 / 30);
      addFrame();
    }
  }

  if (!frames.length) {
    addFrame();
  }

  return frames;
}

export function simulateG1Edu23Program(pythonCode, options = {}) {
  const { mode = 'kid-preview', obstacles = G1_EDU_23_ENV.defaultObstacles, challenge = null } = options;
  const frames = buildG1SimulationFrames(pythonCode, { mode, obstacles, challenge });
  return frames[frames.length - 1] || {
    ...createEmptyG1Edu23State(),
    blocked: false,
    collisions: 0,
    goal: challenge?.goal || null,
  };
}

export function buildG1SimulationFrames(pythonCode, options = {}) {
  return buildLegacyG1SimulationFrames(pythonCode, options);
}
