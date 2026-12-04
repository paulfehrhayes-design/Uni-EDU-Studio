import { getDuetArmCatalog } from './duetArmCatalog.js';
import { DUET_COMMANDS } from './duetCommands.js';

const numberArgument = (name, label, value, min, max, step = 1) => ({
  name,
  label,
  kind: 'number',
  value,
  min,
  max,
  step,
});

const integerArgument = (name, label, value, min, max) => ({
  name,
  label,
  kind: 'integer',
  value,
  min,
  max,
  step: 1,
});

const choiceArgument = (name, label, choices, value) => ({
  name,
  label,
  kind: 'choice',
  choices,
  value,
});

const integerChoiceArgument = (name, label, choices, value) => ({
  name,
  label,
  kind: 'integerChoice',
  choices,
  value,
});

const textArgument = (name, label, value) => ({
  name,
  label,
  kind: 'text',
  value,
});

const SDK_COMMAND_METHODS = {
  stand: 'LocoClient.Start() / SetFsmId(500)',
  walk: 'LocoClient.SetVelocity',
  walktime: 'LocoClient.SetVelocity',
  backward: 'LocoClient.SetVelocity',
  backwardtime: 'LocoClient.SetVelocity',
  sidestep: 'LocoClient.SetVelocity',
  slowwalk: 'LocoClient.SetVelocity',
  slowwalktime: 'LocoClient.SetVelocity',
  fastwalk: 'LocoClient.SetVelocity',
  fastwalktime: 'LocoClient.SetVelocity',
  turn: 'LocoClient.SetVelocity',
  turn_around_180: 'LocoClient.SetVelocity',
  squat_to_stand: 'LocoClient.SetFsmId(706) / Squat2StandUp',
  lie_to_stand: 'LocoClient.SetFsmId(702) / Lie2StandUp',
  stand_to_squat: 'LocoClient.SetFsmId(706) / StandUp2Squat',
  getfsm: 'LocoClient.GetFsmId',
  getactions: 'G1ArmActionClient.GetActionList',
  arm_action: 'G1ArmActionClient.ExecuteAction',
  hold_arm: 'G1ArmActionClient.ExecuteAction + timed hold',
  say: 'AudioClient.TtsMaker',
  getvolume: 'AudioClient.GetVolume',
  setvolume: 'AudioClient.SetVolume',
  led: 'AudioClient.LedControl',
  playstop: 'AudioClient.PlayStop',
};

export const G1_ARM_PRESET_DESCRIPTIONS = Object.freeze({
  'release arm': 'Relax the arms.',
  'two-hand kiss': 'Bring both hands to the face for a kiss.',
  'left kiss': 'Bring the left hand to the face for a kiss.',
  'right kiss': 'Bring the right hand to the face for a kiss.',
  'hands up': 'Raise both hands.',
  clap: 'Clap both hands together.',
  'high five': 'Raise the right hand for a high five.',
  hug: 'Open both arms for a hug.',
  reject: 'Raise the hand in a “no” gesture.',
  'right hand up': 'Raise the right hand.',
  'x-ray': 'Make the X-ray pose.',
  'face wave': 'Wave near the face.',
  'high wave': 'Wave overhead.',
  'shake hand': 'Offer the right hand for a handshake.',
});

const command = (method, label, category, description, args = []) => ({
  method,
  label,
  category,
  description,
  sdkMethod: SDK_COMMAND_METHODS[method] || null,
  adapters: {
    simulator: !['Diagnostics', 'Audio'].includes(category),
    sdk: Boolean(SDK_COMMAND_METHODS[method]) || method === 'wait',
    webRtc: false,
  },
  physicalSupported: Boolean(SDK_COMMAND_METHODS[method]) || method === 'wait',
  args,
  blockType: `g1_command_${method}`,
  blockMessage: /%[1-9]\d*/.test(label)
    ? label
    : `${label}${args.map((_, index) => ` %${index + 1}`).join('')}`,
  stringFields: args.filter((argument) => argument.kind === 'text').map((argument) => argument.name),
  codeTemplate: `robot.${method}(${args.map((argument) => {
    if (argument.kind === 'choice') return `"{{${argument.name}}}"`;
    return `{{${argument.name}}}`;
  }).join(', ')})\n`,
});

const steps = (value = 2) => integerArgument('STEPS', 'steps', value, 1, 20);
const seconds = (value = 1) => numberArgument('SECONDS', 'seconds', value, 0.1, 10, 0.001);
const wholeSeconds = (value = 1) => integerArgument('SECONDS', 'seconds', value, 1, 20);
const degrees = (value = 90) => numberArgument('DEGREES', 'degrees', value, 0, 120);
const direction = (value = 'left') => choiceArgument('DIRECTION', 'direction', [['Left', 'left'], ['Right', 'right']], value);
const level = (value = 'mid') => choiceArgument('LEVEL', 'level', [['High', 'high'], ['Mid', 'mid'], ['Low', 'low']], value);
const ARM_PRESETS = [
  ['Release Arm (99)', 'release arm'],
  ['Two-hand Kiss (11)', 'two-hand kiss'],
  ['Left Kiss (12)', 'left kiss'],
  ['Right Kiss (13)', 'right kiss'],
  ['Hands Up (15)', 'hands up'],
  ['Clap (17)', 'clap'],
  ['High Five (18)', 'high five'],
  ['Hug (19)', 'hug'],
  ['Reject (22)', 'reject'],
  ['Right Hand Up (23)', 'right hand up'],
  ['X-ray (24)', 'x-ray'],
  ['Face Wave (25)', 'face wave'],
  ['High Wave (26)', 'high wave'],
  ['Shake Hand (27)', 'shake hand'],
];
const ARM_HOLD_PRESETS = ARM_PRESETS.filter(([, preset]) => (
  !['release arm', 'clap', 'face wave', 'high wave', 'shake hand'].includes(preset)
));
const expandedArmCatalog = getDuetArmCatalog();
const expandedArmSimulationChoices = [
  ...Object.keys(expandedArmCatalog.poses).map((poseName) => [
    `Pose: ${poseName.replaceAll('_', ' ')}`,
    `pose:${poseName}`,
  ]),
  ...Object.entries(expandedArmCatalog.gestures).map(([gestureName, gesture]) => [
    `Gesture: ${gesture.label}`,
    `gesture:${gestureName}`,
  ]),
  ...DUET_COMMANDS
    .filter((definition) => definition.armPoses)
    .map((definition) => [
      `Sequence: ${definition.label.replace(/%1.*$/, '').trim()}`,
      `sequence:${definition.method}`,
    ]),
];

const commandGroups = [
  [
    command('stand', 'Stand / ready', 'Basics', 'Stand ready to move.'),
    command('wait', 'Wait for %1 seconds', 'Basics', 'Pause for the selected whole number of seconds.', [wholeSeconds()]),
  ],
  [
    command('walk', 'Walk forward', 'Walking', 'Walk forward the selected number of steps. Distance may vary.', [steps()]),
    command('walktime', 'Walk forward for', 'Walking', 'Walk forward for the selected time.', [seconds()]),
    command('backward', 'Walk backward', 'Walking', 'Walk backward the selected number of steps. Distance may vary.', [steps()]),
    command('backwardtime', 'Walk backward for', 'Walking', 'Walk backward for the selected time.', [seconds()]),
    command('sidestep', 'Sidestep %1 for %2 steps', 'Walking', 'Step sideways the selected number of steps (1–20) in the chosen direction.', [
      direction(),
      integerArgument('STEPS', 'steps', 1, 1, 20),
    ]),
    command('slowwalk', 'Slow walk', 'Walking', 'Walk forward slowly for the selected steps. Distance may vary.', [steps()]),
    command('slowwalktime', 'Slow walk for', 'Walking', 'Walk forward slowly for the selected time.', [seconds()]),
    command('fastwalk', 'Fast walk', 'Walking', 'Walk forward quickly for the selected steps. Distance may vary.', [steps()]),
    command('fastwalktime', 'Fast walk for', 'Walking', 'Walk forward quickly for the selected time.', [seconds()]),
    command('turn', 'Turn', 'Walking', 'Turn in the selected direction by about this angle.', [direction(), numberArgument('ANGLE', 'degrees', 90, 5, 180)]),
    command('turn_around_180', 'Turn around about 180° in place', 'Walking', 'Turn in place by about 180°. The SDK uses a timed yaw velocity, so the final angle is approximate; keep the area clear and supervise.', []),
  ],
  [
    command('squat_to_stand', 'Squat to stand', 'Postures', 'Rise from a squat.'),
    command('lie_to_stand', 'Lie to stand', 'Postures', 'Get up from lying down.'),
    command('stand_to_squat', 'Stand to squat', 'Postures', 'Lower into a squat.'),
  ],
  [
    command(
      'arm_action',
      'Run arm preset',
      'Gestures',
      'Run the selected arm preset. Presets that finish raised hold for their recorded action runtime plus 20 seconds, then request Release Arm. Locomotion may continue during the preset. Stop cannot cancel an arm preset after acceptance; keep the area clear.',
      [choiceArgument('ACTION', 'arm preset', ARM_PRESETS, 'hands up')],
    ),
    command(
      'hold_arm',
      'Hold arm pose %1 for %2 seconds',
      'Gestures',
      'Run a static arm preset and keep the program on that pose for the selected time. The SDK does not confirm pose completion or actively maintain joint targets.',
      [choiceArgument('ACTION', 'static arm pose', ARM_HOLD_PRESETS, 'hands up'), seconds(3)],
    ),
    command(
      'simulate_arm_action',
      'Preview arm candidate (tester only)',
      'Gestures',
      'Preview an expanded arm pose, gesture, or sequence in the simulator. This tester-only command does not control the robot or count as physical calibration.',
      [choiceArgument('ACTION', 'arm candidate', expandedArmSimulationChoices, expandedArmSimulationChoices[0][1])],
    ),
    command('waveleft', 'Wave left hand', 'Gestures', 'Preview a left-hand wave.', [level()]),
    command('waveleftDegrees', 'Wave left hand by', 'Gestures', 'Preview a left-hand wave.', [degrees()]),
    command('waveright', 'Wave right hand', 'Gestures', 'Preview a right-hand wave.', [level()]),
    command('waverightDegrees', 'Wave right hand by', 'Gestures', 'Preview a right-hand wave.', [degrees()]),
    command('raisebotharms', 'Raise both arms', 'Gestures', 'Preview raising both arms.', [level()]),
    command('raisebotharmsDegrees', 'Raise both arms by', 'Gestures', 'Preview raising both arms.', [degrees()]),
    command('raiseleftarm', 'Raise left arm', 'Gestures', 'Preview raising the left arm.', [level()]),
    command('raiseleftarmDegrees', 'Raise left arm by', 'Gestures', 'Preview raising the left arm.', [degrees()]),
    command('raiserightarm', 'Raise right arm', 'Gestures', 'Preview raising the right arm.', [level()]),
    command('raiserightarmDegrees', 'Raise right arm by', 'Gestures', 'Preview raising the right arm.', [degrees()]),
    command('kickleft', 'Kick with left leg', 'Gestures', 'Preview a left-leg kick.', [level()]),
    command('kickleftDegrees', 'Kick with left leg by', 'Gestures', 'Preview a left-leg kick.', [degrees()]),
    command('kickright', 'Kick with right leg', 'Gestures', 'Preview a right-leg kick.', [level()]),
    command('kickrightDegrees', 'Kick with right leg by', 'Gestures', 'Preview a right-leg kick.', [degrees()]),
    command('kneeleft', 'Raise left knee', 'Gestures', 'Preview lifting the left knee.'),
    command('kneeright', 'Raise right knee', 'Gestures', 'Preview lifting the right knee.'),
  ],
  [
    command('getfsm', 'Read current motion state', 'Diagnostics', 'Check the current movement mode.'),
    command('getactions', 'List available arm actions', 'Diagnostics', 'List the robot’s available arm actions.'),
  ],
  [
    command('say', 'Speak %1 with voice %2', 'Audio', 'Speak the entered words.', [textArgument('TEXT', 'text', 'Hello'), integerChoiceArgument('SPEAKER', 'speaker', [['Chinese', '0'], ['English', '1']], '1')]),
    command('getvolume', 'Read speaker volume', 'Audio', 'Check the speaker volume.'),
    command('setvolume', 'Set speaker volume to %1', 'Audio', 'Set speaker volume (0–100).', [integerArgument('VOLUME', 'volume', 50, 0, 100)]),
    command('led', 'Set head LED R %1 G %2 B %3', 'Audio', 'Set the head light color.', [
      integerArgument('RED', 'red', 0, 0, 255),
      integerArgument('GREEN', 'green', 160, 0, 255),
      integerArgument('BLUE', 'blue', 255, 0, 255),
    ]),
    command('playstop', 'Stop audio app %1', 'Audio', 'Stop audio from a named app. “example” is a placeholder app name, not a sound; available audio depends on apps installed on the robot.', [textArgument('APP', 'app name', 'example')]),
  ],
];

export const G1_NOMINAL_STEP_METERS = 0.345;
export const G1_NOMINAL_LATERAL_METERS_PER_SECOND = 0.2;
export const G1_NOMINAL_TURN_RATE_RAD_PER_SECOND = 0.6;
export const G1_COMMANDS = Object.freeze(commandGroups.flat());
export const G1_EXECUTABLE_COMMANDS = Object.freeze(
  G1_COMMANDS.filter((entry) => (
    entry.physicalSupported
    && !['hold_arm', 'setvolume', 'squat_to_stand', 'lie_to_stand', 'stand_to_squat'].includes(entry.method)
  )),
);

const COMMAND_BY_METHOD = new Map(G1_COMMANDS.map((entry) => [entry.method, entry]));

function armPresetBlockType(preset) {
  const suffix = preset.replace(/[^a-z0-9]+/gi, '_').replace(/^_|_$/g, '').toLowerCase();
  return `g1_command_arm_action_${suffix}`;
}

function splitArguments(rawArgs) {
  const args = [];
  let current = '';
  let quote = null;
  let escaped = false;
  for (const character of rawArgs) {
    if (escaped) {
      current += character;
      escaped = false;
      continue;
    }
    if (character === '\\' && quote) {
      current += character;
      escaped = true;
      continue;
    }
    if ((character === '"' || character === "'") && (!quote || quote === character)) {
      quote = quote ? null : character;
    } else if (character === ',' && !quote) {
      args.push(current.trim());
      current = '';
      continue;
    }
    current += character;
  }
  if (current.trim()) args.push(current.trim());
  return args;
}

function decodeArgument(raw, definition) {
  if (definition.kind === 'number' || definition.kind === 'integer') {
    const value = Number(raw);
    if (!Number.isFinite(value)) throw new Error(`${definition.label} must be a number.`);
    if (definition.kind === 'integer' && !Number.isInteger(value)) throw new Error(`${definition.label} must be an integer.`);
    const bounded = Math.min(definition.max, Math.max(definition.min, value));
    return Number(bounded.toFixed(3));
  }
  if (definition.kind === 'text') {
    let value;
    try {
      value = JSON.parse(raw);
    } catch {
      if (!raw.startsWith("'") || !raw.endsWith("'") || raw.slice(1, -1).includes("'")) {
        throw new Error(`${definition.label} must be a quoted string.`);
      }
      value = raw.slice(1, -1).replace(/\\\\/g, '\\').replace(/\\'/g, "'");
    }
    if (typeof value !== 'string' || !value.trim() || value.length > 120
      || [...value].some((character) => character.codePointAt(0) < 32 || character.codePointAt(0) === 127)) {
      throw new Error(`${definition.label} must contain 1 to 120 printable characters.`);
    }
    return value;
  }
  if (definition.kind === 'integerChoice') {
    const unquoted = raw.replace(/^(['"])(.*)\1$/, '$2');
    if (!definition.choices.some(([, value]) => value === unquoted)) {
      throw new Error(`${definition.label} must be one of ${definition.choices.map(([, value]) => value).join(', ')}.`);
    }
    return Number(unquoted);
  }
  const unquoted = raw.replace(/^(['"])(.*)\1$/, '$2').toLowerCase();
  if (!definition.choices.some(([, value]) => value === unquoted)) {
    throw new Error(`${definition.label} must be one of ${definition.choices.map(([, value]) => value).join(', ')}.`);
  }
  return unquoted;
}

function formatArgument(value, definition) {
  return definition.kind === 'choice' ? `"${value}"` : definition.kind === 'text' ? JSON.stringify(value) : String(value);
}

function normalizeCommand(method, rawArgs) {
  if (method === 'arm_motion') {
    const args = splitArguments(rawArgs);
    if (args.length !== 1) throw new Error('robot.arm_motion expects one approved motion ID.');
    const workspaceId = decodeArgument(args[0], textArgument('MOTION_ID', 'arm motion ID', ''));
    if (!/^[A-Za-z0-9_.:-]{1,128}$/.test(workspaceId)) {
      throw new Error('Arm motion ID is invalid.');
    }
    return {
      method,
      values: [workspaceId],
      code: `robot.arm_motion(${JSON.stringify(workspaceId)})`,
    };
  }
  if ([
    'pose', 'gesture', 'gesture_for', 'gesture_for_finish',
    'gesture_while_stop', 'gesture_while_finish', 'pose_while',
  ].includes(method)) {
    const args = splitArguments(rawArgs);
    const expected = {
      pose: 3,
      gesture_for: 3,
      gesture_for_finish: 3,
      gesture_while_stop: 2,
      gesture_while_finish: 2,
      pose_while: 1,
    }[method];
    if (
      (method === 'gesture' && ![2, 3].includes(args.length))
      || (method !== 'gesture' && args.length !== expected)
    ) {
      if (method === 'gesture') {
        throw new Error('robot.gesture expects a motion ID and speed, optionally with a cycle count.');
      }
      throw new Error(`robot.${method} expects ${expected} argument${expected === 1 ? '' : 's'}.`);
    }
    const workspaceId = decodeArgument(args[0], textArgument('MOTION_ID', 'arm motion ID', ''));
    if (!/^[A-Za-z0-9_.:-]{1,128}$/.test(workspaceId)) {
      throw new Error('Arm motion ID is invalid.');
    }
    const values = [workspaceId];
    if (method === 'pose') {
      const hold = Number(args[1]);
      const speed = Number(args[2]);
      if (!Number.isFinite(hold) || hold < 0 || hold > 3600) {
        throw new Error('Pose hold duration must be from 0 to 3600 seconds.');
      }
      if (!Number.isFinite(speed) || speed < 0.000001 || speed > 30) {
        throw new Error('Arm speed must be above 0 and no greater than 30 rad/s.');
      }
      values.push(Number(hold.toFixed(3)), Number(speed.toFixed(3)));
    } else if (method === 'gesture') {
      const cycles = args.length === 2 ? 1 : Number(args[1]);
      const speed = Number(args.length === 2 ? args[1] : args[2]);
      if (!Number.isInteger(cycles) || cycles < 1 || cycles > 20) {
        throw new Error('Gesture cycle count must be an integer from 1 to 20.');
      }
      if (!Number.isFinite(speed) || speed < 0.000001 || speed > 30) {
        throw new Error('Arm speed must be above 0 and no greater than 30 rad/s.');
      }
      values.push(cycles, Number(speed.toFixed(3)));
    } else if (method === 'gesture_for' || method === 'gesture_for_finish') {
      const duration = Number(args[1]);
      const speed = Number(args[2]);
      if (!Number.isFinite(duration) || duration < 0.01 || duration > 3600) {
        throw new Error('Gesture run duration must be from 0.01 to 3600 seconds.');
      }
      if (!Number.isFinite(speed) || speed < 0.000001 || speed > 30) {
        throw new Error('Arm speed must be above 0 and no greater than 30 rad/s.');
      }
      values.push(Number(duration.toFixed(3)), Number(speed.toFixed(3)));
    } else if (method === 'gesture_while_stop' || method === 'gesture_while_finish') {
      const speed = Number(args[1]);
      if (!Number.isFinite(speed) || speed < 0.000001 || speed > 30) {
        throw new Error('Arm speed must be above 0 and no greater than 30 rad/s.');
      }
      values.push(Number(speed.toFixed(3)));
    }
    return {
      method,
      values,
      code: `robot.${method}(${values.map((value, index) => (
        index === 0 ? JSON.stringify(value) : String(value)
      )).join(', ')})`,
    };
  }
  if (method === 'shared_motion') {
    const args = splitArguments(rawArgs);
    if (args.length !== 1) throw new Error('robot.shared_motion expects one motion ID.');
    const motionId = decodeArgument(args[0], textArgument('MOTION_ID', 'shared motion ID', ''));
    if (!/^[a-z][a-z0-9_]{0,63}$/.test(motionId)) {
      throw new Error('Shared motion ID is invalid.');
    }
    return {
      method,
      values: [motionId],
      code: `robot.shared_motion(${JSON.stringify(motionId)})`,
    };
  }
  const definition = COMMAND_BY_METHOD.get(method);
  if (!definition) throw new Error(`Unknown robot command: ${method}`);
  const args = splitArguments(rawArgs);
  if (method === 'sidestep' && args.length === 1) args.push('1');
  if (method === 'turn' && args.length === 1) args.push('90');
  if (args.length !== definition.args.length) {
    throw new Error(`robot.${method} expects ${definition.args.length} argument${definition.args.length === 1 ? '' : 's'}.`);
  }
  const values = args.map((argument, index) => decodeArgument(argument, definition.args[index]));
  const code = `robot.${method}(${values.map((value, index) => formatArgument(value, definition.args[index])).join(', ')})`;
  return { method, values, code };
}

const MIN_DISTANCE_METERS = 0.1;
const MAX_DISTANCE_METERS = 40;
export const LEGACY_ARM_ACTIONS_THAT_HOLD = new Set([
  'hands up',
  'high five',
  'hug',
  'reject',
  'right hand up',
  'shake hand',
  'x-ray',
]);

const LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS = 20;

function estimatedLegacyCommandDuration(node) {
  if (node.type !== 'command') return 0;
  const [first, second] = node.values;
  if (node.method === 'wait') return first;
  if (node.method.endsWith('time')) return first;
  if (['walk', 'backward', 'slowwalk', 'fastwalk'].includes(node.method)) {
    const speed = node.method.startsWith('slow') ? 0.2 : node.method.startsWith('fast') ? 0.8 : 0.4;
    return first * 0.345 / speed;
  }
  if (node.method === 'sidestep') return second * 0.345 / 0.2;
  if (node.method === 'turn') return (second * Math.PI / 180) / 0.6;
  if (node.method === 'turn_around_180') return Math.PI / 0.6;
  if (node.method === 'hold_arm') return Math.max(2, second);
  if (node.method === 'arm_action') return 2;
  if (node.method === 'pose') return second;
  if (node.method === 'gesture_for' || node.method === 'gesture_for_finish') return first;
  return 0;
}

function uniqueArmFlowStates(states) {
  return [...new Map(states.map((state) => [
    `${state.explicitHold ?? ''}|${state.autoHoldRemaining.toFixed(3)}|${state.heldGesture ?? ''}`,
    state,
  ])).values()];
}

function advanceArmActionFlow(nodes, initialStates = [{ explicitHold: null, autoHoldRemaining: 0, heldGesture: null }]) {
  let states = initialStates;
  for (const node of nodes) {
    if (node.type === 'concurrent') {
      const armAction = node.actions.find((action) => (
        action.type === 'command' && [
          'arm_action', 'hold_arm', 'arm_motion', 'pose', 'gesture', 'gesture_for',
          'gesture_for_finish', 'gesture_while_stop', 'gesture_while_finish', 'pose_while',
        ].includes(action.method)
      ));
      const otherDuration = Math.max(
        0,
        ...node.actions
          .filter((action) => action !== armAction)
          .map(estimatedLegacyCommandDuration),
      );
      const armDuration = armAction ? estimatedLegacyCommandDuration(armAction) : 0;
      const result = armAction
        ? advanceArmActionFlow([armAction], states)
        : { states, conflict: null };
      if (result.conflict) return result;
      const elapsedAfterArm = Math.max(0, Math.max(armDuration, otherDuration) - armDuration);
      states = uniqueArmFlowStates(result.states.map((state) => ({
        ...state,
        autoHoldRemaining: Math.max(0, state.autoHoldRemaining - elapsedAfterArm),
        heldGesture: state.autoHoldRemaining > elapsedAfterArm ? state.heldGesture : null,
      })));
      continue;
    }
    if (node.type === 'repeat') {
      for (let iteration = 0; iteration < node.times; iteration += 1) {
        const result = advanceArmActionFlow(node.body, states);
        if (result.conflict) return result;
        states = result.states;
      }
      continue;
    }
    if (node.type === 'condition') {
      const branches = typeof node.value === 'boolean'
        ? [node.value ? node.then : node.else]
        : [node.then, node.else];
      const results = branches.map((branch) => advanceArmActionFlow(branch, states));
      const conflict = results.find((result) => result.conflict)?.conflict;
      if (conflict) return { states, conflict };
      states = uniqueArmFlowStates(results.flatMap((result) => result.states));
      continue;
    }
    const nextStates = [];
    for (const state of states) {
      if (node.type !== 'command' || ![
        'arm_action', 'hold_arm', 'arm_motion', 'pose', 'gesture', 'gesture_for',
        'gesture_for_finish', 'gesture_while_stop', 'gesture_while_finish', 'pose_while',
      ].includes(node.method)) {
        const duration = estimatedLegacyCommandDuration(node);
        nextStates.push({
          ...state,
          autoHoldRemaining: Math.max(0, state.autoHoldRemaining - duration),
          heldGesture: state.autoHoldRemaining > duration ? state.heldGesture : null,
        });
        continue;
      }
      const preset = node.values[0];
      if (node.method === 'arm_action' && preset === 'release arm') {
        if (state.explicitHold) {
          nextStates.push({ explicitHold: null, autoHoldRemaining: 0, heldGesture: null });
          continue;
        }
        if (state.autoHoldRemaining > 0) {
          return {
            states,
            conflict: {
              previousAction: state.heldGesture,
              nextAction: preset,
              remaining: state.autoHoldRemaining,
            },
          };
        }
        nextStates.push({ explicitHold: null, autoHoldRemaining: 0, heldGesture: null });
        continue;
      }
      if (state.explicitHold) {
        return {
          states,
          conflict: { previousAction: state.explicitHold, nextAction: preset, explicit: true },
        };
      }
      if (state.autoHoldRemaining > 0) {
        return {
          states,
          conflict: {
            previousAction: state.heldGesture,
            nextAction: preset,
            remaining: state.autoHoldRemaining,
          },
        };
      }
      if ([
        'arm_motion', 'pose', 'gesture', 'gesture_for', 'gesture_for_finish',
        'gesture_while_stop', 'gesture_while_finish', 'pose_while',
      ].includes(node.method)) {
        nextStates.push(state);
        continue;
      }
      if (node.method === 'hold_arm') {
        nextStates.push({ explicitHold: preset, autoHoldRemaining: 0, heldGesture: null });
      } else if (LEGACY_ARM_ACTIONS_THAT_HOLD.has(preset)) {
        nextStates.push({
          explicitHold: null,
          autoHoldRemaining: LEGACY_HELD_ACTION_EXTRA_HOLD_SECONDS,
          heldGesture: preset,
        });
      } else {
        nextStates.push({ explicitHold: null, autoHoldRemaining: 0, heldGesture: null });
      }
    }
    states = uniqueArmFlowStates(nextStates);
  }
  return { states, conflict: null };
}

function validateLegacyArmActionFlow(nodes) {
  const { conflict } = advanceArmActionFlow(nodes);
  if (!conflict) return;
  if (!conflict.explicit) {
    throw new Error(
      `Cannot submit or run this Legacy sequence: the ${conflict.previousAction} gesture is still active for about ${conflict.remaining.toFixed(1)} more seconds. The arm action "${conflict.nextAction}" cannot run during that 20-second hold. Add a wait until the gesture returns to its default position, or move "${conflict.nextAction}" after it.`,
    );
  }
  throw new Error(
    `Cannot submit or run this Legacy sequence: the ${conflict.previousAction} pose is intentionally held. The arm action "${conflict.nextAction}" cannot run until robot.arm_action("release arm") is used to release the pose.`,
  );
}

function nextProgramLine(lines, index) {
  while (index < lines.length && (!lines[index].text || lines[index].text.startsWith('#'))) index += 1;
  return index;
}

function parseDistanceCondition(text, lineNumber) {
  const match = text.match(/^if\s+robot\.(front|rear)_distance_m\(\)\s*(<=|>=|==|!=|<|>)\s*(-?(?:\d+(?:\.\d*)?|\.\d+))\s*:\s*$/);
  if (!match) return null;
  const [, sector, operator, rawThreshold] = match;
  const sensor = `${sector}_distance_m`;
  const threshold = Number(rawThreshold);
  if (!Number.isFinite(threshold) || threshold < MIN_DISTANCE_METERS || threshold > MAX_DISTANCE_METERS) {
    throw new Error(`Distance threshold on line ${lineNumber} must be between ${MIN_DISTANCE_METERS} and ${MAX_DISTANCE_METERS} meters.`);
  }
  return {
    type: 'condition',
    sensor,
    operator,
    threshold,
    code: `robot.${sensor}() ${operator} ${threshold}`,
  };
}

const LEGACY_LOCOMOTION_METHODS = new Set([
  'walk', 'walktime', 'backward', 'backwardtime', 'sidestep',
  'slowwalk', 'slowwalktime', 'fastwalk', 'fastwalktime',
  'turn', 'turn_around_180',
]);
const LEGACY_ARM_METHODS = new Set([
  'arm_action', 'hold_arm', 'arm_motion', 'pose', 'gesture', 'gesture_for',
  'gesture_for_finish', 'gesture_while_stop', 'gesture_while_finish', 'pose_while',
]);
const LEGACY_POSTURE_METHODS = new Set(['stand', 'squat_to_stand', 'lie_to_stand', 'stand_to_squat']);

function validateConcurrentActions(actions, lineNumber) {
  const resources = actions.map(({ method }) => (
    LEGACY_LOCOMOTION_METHODS.has(method)
      ? 'locomotion'
      : LEGACY_ARM_METHODS.has(method)
        ? 'arm'
        : LEGACY_POSTURE_METHODS.has(method)
          ? 'posture'
          : method === 'shared_motion' ? 'unknown' : 'other'
  ));
  if (resources.includes('posture')) {
    throw new Error(`Concurrent actions on line ${lineNumber} cannot include posture commands.`);
  }
  if (resources.filter((resource) => resource === 'arm').length > 1) {
    throw new Error(`Concurrent actions on line ${lineNumber} cannot run two arm commands at once.`);
  }
  if (resources.filter((resource) => resource === 'locomotion').length > 1) {
    throw new Error(`Concurrent actions on line ${lineNumber} cannot run two locomotion commands at once.`);
  }
  if (!resources.some((resource) => ['arm', 'locomotion', 'unknown'].includes(resource))) {
    throw new Error(`Concurrent actions on line ${lineNumber} must include an arm or locomotion command.`);
  }
}

function parseLines(lines, startIndex, indentLevel, depth, booleanVariables = new Set()) {
  if (depth > 5) throw new Error('Programs may be nested at most five levels.');
  const nodes = [];
  let index = startIndex;
  while (index < lines.length) {
    const { indent, text, lineNumber } = lines[index];
    if (!text || text.startsWith('#')) {
      index += 1;
      continue;
    }
    if (indent < indentLevel) break;
    if (indent > indentLevel) throw new Error(`Unexpected indentation on line ${lineNumber}.`);

    const booleanAssignment = text.match(/^([A-Za-z_]\w*)\s*=\s*(True|False)\s*;?$/);
    if (booleanAssignment) {
      const [, name, rawValue] = booleanAssignment;
      booleanVariables.add(name);
      nodes.push({
        type: 'boolean_assignment',
        name,
        value: rawValue === 'True',
        code: `${name} = ${rawValue}`,
      });
      index += 1;
      continue;
    }

    let condition = parseDistanceCondition(text, lineNumber);
    const booleanLiteralCondition = !condition && text.match(/^if\s+(True|False)\s*:\s*$/);
    if (booleanLiteralCondition) {
      const value = booleanLiteralCondition[1] === 'True';
      condition = {
        type: 'condition',
        value,
        code: booleanLiteralCondition[1],
      };
    }
    const booleanCondition = !condition && text.match(/^if\s+([A-Za-z_]\w*)\s*:\s*$/);
    if (booleanCondition) {
      const variable = booleanCondition[1];
      if (!booleanVariables.has(variable)) {
        throw new Error(`Boolean condition on line ${lineNumber} uses '${variable}' before it is assigned a boolean value.`);
      }
      condition = {
        type: 'condition',
        variable,
        code: variable,
      };
    }
    if (condition) {
      let bodyStart = nextProgramLine(lines, index + 1);
      if (bodyStart >= lines.length || lines[bodyStart].indent <= indentLevel) {
        throw new Error(`Conditional on line ${lineNumber} has no body.`);
      }
      const [thenBody, nextIndex] = parseLines(
        lines, bodyStart, lines[bodyStart].indent, depth + 1, new Set(booleanVariables),
      );
      if (!thenBody.length) throw new Error(`Conditional on line ${lineNumber} has no body.`);
      index = nextProgramLine(lines, nextIndex);
      let elseBody = [];
      if (index < lines.length && lines[index].indent === indentLevel && lines[index].text === 'else:') {
        const elseLineNumber = lines[index].lineNumber;
        bodyStart = nextProgramLine(lines, index + 1);
        if (bodyStart >= lines.length || lines[bodyStart].indent <= indentLevel) {
          throw new Error(`Else branch on line ${elseLineNumber} has no body.`);
        }
        const parsedElse = parseLines(
          lines, bodyStart, lines[bodyStart].indent, depth + 1, new Set(booleanVariables),
        );
        [elseBody, index] = parsedElse;
        if (!elseBody.length) throw new Error(`Else branch on line ${elseLineNumber} has no body.`);
      }
      nodes.push({ ...condition, then: thenBody, else: elseBody });
      continue;
    }

    if (text === 'with robot.concurrent():') {
      const bodyStart = nextProgramLine(lines, index + 1);
      if (bodyStart >= lines.length || lines[bodyStart].indent <= indentLevel) {
        throw new Error(`Concurrent action on line ${lineNumber} needs one action in each slot.`);
      }
      const [actions, nextIndex] = parseLines(
        lines, bodyStart, lines[bodyStart].indent, depth + 1, new Set(booleanVariables),
      );
      if (actions.length !== 2 || actions.some((node) => node.type !== 'command')) {
        throw new Error(`Concurrent action on line ${lineNumber} must contain exactly two simple robot commands.`);
      }
      validateConcurrentActions(actions, lineNumber);
      nodes.push({ type: 'concurrent', actions });
      index = nextIndex;
      continue;
    }

    const loop = text.match(/^for\s+\w+\s+in\s+range\(\s*(?:0\s*,\s*)?(\d+)\s*\)\s*:\s*$/);
    if (loop) {
      const times = Number(loop[1]);
      if (times < 1 || times > 20) throw new Error(`Loop count on line ${lineNumber} must be between 1 and 20.`);
      index = nextProgramLine(lines, index + 1);
      if (index >= lines.length || lines[index].indent <= indentLevel) throw new Error(`Loop on line ${lineNumber} has no body.`);
      const bodyVariables = new Set(booleanVariables);
      const [body, nextIndex] = parseLines(lines, index, lines[index].indent, depth + 1, bodyVariables);
      nodes.push({ type: 'repeat', times, body });
      bodyVariables.forEach((name) => booleanVariables.add(name));
      index = nextIndex;
      continue;
    }

    const call = text.match(/^robot\.([A-Za-z]\w*)\((.*)\);?$/);
    if (!call) throw new Error(`Unsupported statement on line ${lineNumber}. Use a robot command, bounded for/range loop, boolean condition, or supported sensor condition.`);
    nodes.push({ type: 'command', ...normalizeCommand(call[1], call[2]) });
    index += 1;
  }
  return [nodes, index];
}

export function parseG1Program(code = '') {
  const lines = code.replace(/\r/g, '').split('\n').map((raw, index) => {
    const indent = raw.match(/^\s*/)[0].replace(/\t/g, '  ').length;
    return { indent, text: raw.trim(), lineNumber: index + 1 };
  });
  const [nodes, endIndex] = parseLines(lines, 0, 0, 0, new Set());
  if (endIndex < lines.length && lines.slice(endIndex).some(({ text }) => text && !text.startsWith('#'))) {
    throw new Error(`Invalid indentation on line ${lines[endIndex].lineNumber}.`);
  }
  const normalized = nodes;
  const validatePoseWhile = (programNodes, inConcurrent = false) => {
    programNodes.forEach((node) => {
      if (node.method === 'pose_while' && !inConcurrent) {
        throw new Error('robot.pose_while must be used inside with robot.concurrent().');
      }
      if (['gesture_while_stop', 'gesture_while_finish'].includes(node.method) && !inConcurrent) {
        throw new Error(`robot.${node.method} must be used inside with robot.concurrent().`);
      }
      if (node.type === 'concurrent') validatePoseWhile(node.actions, true);
      if (node.type === 'repeat') validatePoseWhile(node.body);
      if (node.type === 'condition') {
        validatePoseWhile(node.then);
        validatePoseWhile(node.else);
      }
    });
  };
  validatePoseWhile(normalized);
  const commandCount = (programNodes) => programNodes.reduce((total, node) => {
    if (node.type === 'command') return total + 1;
    if (node.type === 'boolean_assignment') return total;
    if (node.type === 'repeat') return total + node.times * commandCount(node.body);
    if (node.type === 'concurrent') return total + commandCount(node.actions);
    return total + Math.max(commandCount(node.then), commandCount(node.else));
  }, 0);
  if (commandCount(normalized) > 400) {
    throw new Error('Programs may contain at most 400 expanded commands per execution path.');
  }
  validateLegacyArmActionFlow(normalized);
  return normalized;
}

export function flattenG1Commands(nodes, result = []) {
  nodes.forEach((node) => {
    if (node.type === 'command') {
      result.push(node);
      return;
    }
    if (node.type === 'condition') {
      throw new Error('Programs with distance conditions cannot be flattened without sensor data.');
    }
    if (node.type === 'concurrent') {
      throw new Error('Concurrent programs cannot be flattened without losing their timing.');
    }
    if (node.type === 'boolean_assignment') return;
    for (let count = 0; count < node.times; count += 1) flattenG1Commands(node.body, result);
  });
  return result;
}

export function formatG1Program(nodes, indent = 0) {
  const padding = ' '.repeat(indent);
  return nodes.map((node) => {
    if (node.type === 'command') return `${padding}${node.code}`;
    if (node.type === 'boolean_assignment') return `${padding}${node.code}`;
    if (node.type === 'repeat') {
      return `${padding}for _ in range(${node.times}):\n${formatG1Program(node.body, indent + 4)}`;
    }
    if (node.type === 'concurrent') {
      return `${padding}with robot.concurrent():\n${node.actions
        .map((action) => `${' '.repeat(indent + 4)}${action.code}`)
        .join('\n')}`;
    }
    const thenBody = formatG1Program(node.then, indent + 4);
    const elseBody = node.else.length
      ? `\n${padding}else:\n${formatG1Program(node.else, indent + 4)}`
      : '';
    return `${padding}if ${node.code}:\n${thenBody}${elseBody}`;
  }).join('\n');
}

export function getG1BlocklyConcurrentBlock() {
  return {
    type: 'g1_concurrent_action',
    category: 'Concurrent actions',
    message0: 'Do %1 while %2',
    args0: [
      { type: 'input_statement', name: 'DO' },
      { type: 'input_statement', name: 'WHILE' },
    ],
    previousStatement: null,
    nextStatement: null,
    colour: 210,
    tooltip: 'Start one arm or locomotion command alongside another. The next block starts when both commands finish.',
  };
}

export function getG1BlocklyConditionBlocks() {
  return [
    {
      type: 'g1_front_distance_m',
      message0: 'Front obstacle distance (m)',
      output: 'Number',
      colour: 200,
      tooltip: 'Distance to the closest obstacle in the forward MID-360 sector.',
      codeTemplate: 'robot.front_distance_m()',
    },
    {
      type: 'g1_rear_distance_m',
      message0: 'Rear obstacle distance (m)',
      output: 'Number',
      colour: 200,
      tooltip: 'Distance to the closest obstacle in the rear MID-360 sector.',
      codeTemplate: 'robot.rear_distance_m()',
    },
  ];
}

export function getG1BlocklyCommandBlocks(commands = G1_EXECUTABLE_COMMANDS) {
  return commands.flatMap((definition) => {
    const variants = definition.method === 'arm_action'
      ? definition.args[0].choices.map(([presetLabel, preset]) => ({
        ...definition,
        description: G1_ARM_PRESET_DESCRIPTIONS[preset],
        type: armPresetBlockType(preset),
        message: `Arm preset: ${presetLabel.replace(/ \(\d+\)$/, '')}`,
        args: [],
        codeTemplate: `robot.arm_action(${JSON.stringify(preset)})\n`,
        armPreset: preset,
      }))
      : definition.method === 'turn'
        ? [
          {
            ...definition,
            type: definition.blockType,
            message: definition.blockMessage,
          },
          ...[
            ['left', 'Turn left (105°)'],
            ['right', 'Turn right (105°)'],
          ].map(([fixedTurnDirection, message]) => ({
            ...definition,
            type: `g1_command_turn_${fixedTurnDirection}_105`,
            message,
            args: [],
            codeTemplate: `robot.turn("${fixedTurnDirection}", 105)\n`,
            fixedTurnDirection,
          })),
        ]
      : [{
        ...definition,
        type: definition.blockType,
        message: definition.blockMessage,
      }];

    return variants.map((variant) => ({
      type: variant.type,
      category: definition.category,
      armPreset: variant.armPreset,
      fixedTurnDirection: variant.fixedTurnDirection,
      message0: variant.message,
      args0: variant.args.map((argument) => ['number', 'integer'].includes(argument.kind)
        ? { type: 'field_number', name: argument.name, value: argument.value, min: argument.min, max: argument.max, precision: argument.step }
        : argument.kind === 'text'
          ? { type: 'field_input', name: argument.name, text: argument.value }
          : { type: 'field_dropdown', name: argument.name, options: argument.choices }),
      previousStatement: null,
      nextStatement: null,
      colour: definition.category === 'Gestures' ? 280 : definition.category === 'Audio' ? 210 : definition.category === 'Diagnostics' ? 230 : 160,
      tooltip: !definition.physicalSupported
        ? `${definition.description} This action is only available in the simulator.`
        : !definition.adapters.simulator
          ? `${variant.description} This action runs on the robot and has no simulator preview.`
          : definition.method === 'arm_action'
            ? `${variant.description} Stop cannot cancel an arm preset; keep the area clear.`
            : variant.description,
      codeTemplate: variant.codeTemplate,
      stringFields: variant.stringFields,
    }));
  });
}
