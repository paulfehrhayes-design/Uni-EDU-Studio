import {
  flattenG1Commands,
  formatG1Program,
  parseG1Program,
} from './g1Commands.js';

const MAX_CAPTURE_COMMANDS = 20;
const MAX_CAPTURE_COMMAND_SECONDS = 300;
const MAX_COMMAND_CODE_LENGTH = 10_000;
const MAX_CAPTURE_NAME_LENGTH = 40;

const LEGACY_CAPTURE_COMMANDS = new Set([
  'stand',
  'walk',
  'walktime',
  'backward',
  'backwardtime',
  'fastwalk',
  'fastwalktime',
  'sidestep',
  'slowwalk',
  'slowwalktime',
  'turn',
  'turn_around_180',
  'arm_action',
  'hold_arm',
  'wait',
]);

const LEGACY_PHYSICAL_COMMANDS = new Set([
  'walk',
  'walktime',
  'backward',
  'backwardtime',
  'fastwalk',
  'fastwalktime',
  'sidestep',
  'slowwalk',
  'slowwalktime',
  'turn',
  'turn_around_180',
  'arm_action',
  'hold_arm',
]);

const LEGACY_LOCOMOTION_COMMANDS = new Set([
  'stand',
  'walk',
  'walktime',
  'backward',
  'backwardtime',
  'fastwalk',
  'fastwalktime',
  'sidestep',
  'slowwalk',
  'slowwalktime',
  'turn',
  'turn_around_180',
]);

function validateCaptureInput(name, code, controllerName) {
  if (typeof name !== 'string') {
    throw new Error('Enter a name for the position capture.');
  }
  const normalizedName = name.trim();
  if (
    !normalizedName
    || normalizedName.length > MAX_CAPTURE_NAME_LENGTH
    || [...normalizedName].some((character) => (
      character.codePointAt(0) < 32 || character.codePointAt(0) === 127
    ))
  ) {
    throw new Error(`Position capture names must contain 1 to ${MAX_CAPTURE_NAME_LENGTH} printable characters.`);
  }
  if (typeof code !== 'string' || code.length > MAX_COMMAND_CODE_LENGTH) {
    throw new Error(`${controllerName} command code must be text no longer than ${MAX_COMMAND_CODE_LENGTH} characters.`);
  }
  return normalizedName;
}

function validateSequentialCommands(nodes, controllerName) {
  const hasUnsupportedNode = (items) => items.some((node) => (
    node.type === 'repeat'
      ? hasUnsupportedNode(node.body)
      : node.type !== 'command'
  ));
  if (hasUnsupportedNode(nodes)) {
    throw new Error(`${controllerName} position capture supports sequential commands and bounded loops, not conditions or concurrent blocks.`);
  }
}

function validateCommandCount(commands, controllerName) {
  if (commands.length > MAX_CAPTURE_COMMANDS) {
    throw new Error(`${controllerName} position captures may contain at most ${MAX_CAPTURE_COMMANDS} expanded commands.`);
  }
  if (!commands.length) {
    throw new Error('Add one or more approved robot commands before recording.');
  }
}

function validateCommandDuration(seconds) {
  if (seconds > MAX_CAPTURE_COMMAND_SECONDS) {
    throw new Error('The estimated command sequence exceeds the five-minute capture limit.');
  }
}

function estimateLegacyCommandSeconds(command) {
  const { method, values } = command;
  if (['walktime', 'backwardtime', 'slowwalktime', 'fastwalktime', 'wait'].includes(method)) {
    return values[0];
  }
  if (method === 'hold_arm') return values[1];
  if (['walk', 'backward', 'slowwalk'].includes(method)) return values[0] * 2.5;
  if (method === 'fastwalk') return values[0] * 0.345 / 0.8;
  if (method === 'sidestep') return values[1] * 2.5;
  if (method === 'turn') return values[1] / 6;
  if (method === 'turn_around_180' || method === 'arm_action') return 30;
  return method === 'stand' ? 10 : 0;
}

export function validateLegacyPositionCapture(name, code) {
  const normalizedName = validateCaptureInput(name, code, 'Legacy');
  const nodes = parseG1Program(code);
  validateSequentialCommands(nodes, 'Legacy');
  const commands = flattenG1Commands(nodes);
  validateCommandCount(commands, 'Legacy');

  if (commands.some(({ method }) => !LEGACY_CAPTURE_COMMANDS.has(method))) {
    throw new Error('Legacy position captures allow standing, conservative walking and turns, approved arm actions, and waits only.');
  }
  if (!commands.some(({ method }) => LEGACY_PHYSICAL_COMMANDS.has(method))) {
    throw new Error('Add at least one approved arm or locomotion command before recording.');
  }
  validateCommandDuration(commands.reduce(
    (total, command) => total + estimateLegacyCommandSeconds(command),
    0,
  ));

  return {
    name: normalizedName,
    code: formatG1Program(nodes),
    usesLocomotion: commands.some(({ method }) => LEGACY_LOCOMOTION_COMMANDS.has(method)),
  };
}
