import test from 'node:test';
import assert from 'node:assert/strict';
import * as Blockly from 'blockly';
import { pythonGenerator } from 'blockly/python';
import recordedMotions from '../../g1-recorded-motions.json' with { type: 'json' };
import { flattenG1Commands, formatG1Program, G1_COMMANDS, G1_EXECUTABLE_COMMANDS, G1_NOMINAL_LATERAL_METERS_PER_SECOND, G1_NOMINAL_STEP_METERS, LEGACY_ARM_ACTIONS_THAT_HOLD, getG1BlocklyCommandBlocks, getG1BlocklyConcurrentBlock, getG1BlocklyConditionBlocks, parseG1Program } from './g1Commands.js';
import {
  compileLegacyApprovedMotionPrompt,
  compileLegacyVisionMotion,
  compileMotionPrompt,
} from './textToMotion.js';
import { buildG1SimulationFrames } from './g1Edu23Env.js';
import { DEFAULT_ARM_POSE_RAD } from './g1ArmTrajectory.js';
import { getDuetArmCatalog, getDuetArmPoseTarget } from './duetArmCatalog.js';
import { G1_MESH_ARM_JOINT_NAMES } from './g1MeshRigAxes.js';

test('G1 command catalog emits matching bounded Blockly commands', () => {
  const blocks = getG1BlocklyCommandBlocks();
  assert.ok(blocks.some((block) => block.type === 'g1_command_walk'));
  assert.ok(blocks.some((block) => block.type === 'g1_command_backwardtime'));
  assert.ok(blocks.every((block) => block.codeTemplate.startsWith('robot.')));
  assert.deepEqual(
    blocks.map((block) => block.type),
    [
      ...G1_EXECUTABLE_COMMANDS.filter((command) => command.method !== 'arm_action')
        .slice(0, 12).map((command) => command.blockType),
      'g1_command_turn_left_105',
      'g1_command_turn_right_105',
      'g1_command_turn_around_180',
      'g1_command_arm_action_release_arm',
      'g1_command_arm_action_two_hand_kiss',
      'g1_command_arm_action_left_kiss',
      'g1_command_arm_action_right_kiss',
      'g1_command_arm_action_hands_up',
      'g1_command_arm_action_clap',
      'g1_command_arm_action_high_five',
      'g1_command_arm_action_hug',
      'g1_command_arm_action_reject',
      'g1_command_arm_action_right_hand_up',
      'g1_command_arm_action_x_ray',
      'g1_command_arm_action_face_wave',
      'g1_command_arm_action_high_wave',
      'g1_command_arm_action_shake_hand',
      'g1_command_getfsm',
      'g1_command_getactions',
      'g1_command_say',
      'g1_command_getvolume',
      'g1_command_led',
      'g1_command_playstop',
    ],
  );
  assert.ok(blocks.every((block) => G1_EXECUTABLE_COMMANDS.some((command) => (
    command.blockType === block.type
    || Boolean(block.fixedTurnDirection)
    || (command.method === 'arm_action' && block.armPreset && command.args[0].choices.some(([, preset]) => preset === block.armPreset))
  ))));
  assert.deepEqual(
    blocks.filter((block) => block.fixedTurnDirection).map((block) => [
      block.message0,
      block.codeTemplate,
      block.args0,
    ]),
    [
      ['Turn left (105°)', 'robot.turn("left", 105)\n', []],
      ['Turn right (105°)', 'robot.turn("right", 105)\n', []],
    ],
  );
  assert.ok(G1_COMMANDS.some((command) => command.method === 'hold_arm'));
  assert.ok(!G1_EXECUTABLE_COMMANDS.some((command) => command.method === 'hold_arm'));
  assert.ok(getG1BlocklyCommandBlocks(G1_COMMANDS).some((block) => block.type === 'g1_command_hold_arm'));
  assert.ok(G1_EXECUTABLE_COMMANDS.some((command) => command.method === 'arm_action' && command.category === 'Gestures'));
  assert.ok(getG1BlocklyCommandBlocks(G1_COMMANDS).some((block) => block.type === 'g1_command_kickleftDegrees'));
  assert.deepEqual(
    G1_EXECUTABLE_COMMANDS.slice(0, 12).map((command) => command.method),
    ['stand', 'wait', 'walk', 'walktime', 'backward', 'backwardtime', 'sidestep', 'slowwalk', 'slowwalktime', 'fastwalk', 'fastwalktime', 'turn'],
  );
  assert.deepEqual(
    G1_EXECUTABLE_COMMANDS.filter((command) => command.category === 'Postures').map(({ method }) => method),
    [],
  );
  assert.ok(G1_COMMANDS.some((command) => command.method === 'squat_to_stand'));
  assert.ok(!blocks.some((block) => ['g1_command_squat_to_stand', 'g1_command_lie_to_stand', 'g1_command_stand_to_squat'].includes(block.type)));
  assert.equal(G1_COMMANDS.find((command) => command.method === 'squat_to_stand').sdkMethod, 'LocoClient.SetFsmId(706) / Squat2StandUp');
  assert.equal(G1_COMMANDS.find((command) => command.method === 'lie_to_stand').sdkMethod, 'LocoClient.SetFsmId(702) / Lie2StandUp');
  assert.equal(G1_COMMANDS.find((command) => command.method === 'stand_to_squat').sdkMethod, 'LocoClient.SetFsmId(706) / StandUp2Squat');
  assert.equal(G1_EXECUTABLE_COMMANDS[0].sdkMethod, 'LocoClient.Start() / SetFsmId(500)');
  assert.equal(G1_EXECUTABLE_COMMANDS[1].sdkMethod, null);
  assert.match(G1_EXECUTABLE_COMMANDS.find((command) => command.method === 'wait').description, /Pause/);
  assert.ok(G1_EXECUTABLE_COMMANDS.filter((command) => ['walk', 'walktime', 'backward', 'backwardtime', 'sidestep', 'slowwalk', 'slowwalktime', 'fastwalk', 'fastwalktime', 'turn'].includes(command.method))
    .every((command) => command.sdkMethod === 'LocoClient.SetVelocity'));
  assert.match(G1_EXECUTABLE_COMMANDS.find((command) => command.method === 'walk').description, /Walk forward/);
  assert.match(G1_EXECUTABLE_COMMANDS.find((command) => command.method === 'walk').description, /may vary/);
  assert.ok(G1_EXECUTABLE_COMMANDS.some((command) => command.method === 'getactions' && command.sdkMethod === 'G1ArmActionClient.GetActionList'));
  assert.ok(G1_EXECUTABLE_COMMANDS.some((command) => command.method === 'say' && command.sdkMethod === 'AudioClient.TtsMaker'));
  const audioMethods = ['say', 'getvolume', 'led', 'playstop'];
  assert.deepEqual(
    G1_EXECUTABLE_COMMANDS.filter((command) => command.category === 'Audio').map(({ method }) => method),
    audioMethods,
  );
  assert.ok(audioMethods.every((method) => blocks.some((block) => block.type === `g1_command_${method}`)));
  assert.ok(G1_COMMANDS.some((command) => command.method === 'setvolume'));
  assert.ok(!G1_EXECUTABLE_COMMANDS.some((command) => command.method === 'setvolume'));
  assert.ok(!blocks.some((block) => block.type === 'g1_command_setvolume'));
  const sayBlock = blocks.find((block) => block.type === 'g1_command_say');
  assert.deepEqual(sayBlock.stringFields, ['TEXT']);
  assert.equal(sayBlock.args0[0].type, 'field_input');
  assert.equal(sayBlock.args0[1].type, 'field_dropdown');
  assert.equal(sayBlock.message0, 'Speak %1 with voice %2');
  assert.ok(G1_EXECUTABLE_COMMANDS.filter((command) => ['Audio', 'Diagnostics'].includes(command.category))
    .every((command) => !command.adapters.simulator));
  assert.ok(G1_COMMANDS.filter((command) => !['Audio', 'Diagnostics'].includes(command.category))
    .every((entry) => entry.adapters.simulator));
  assert.ok(G1_COMMANDS.every((entry) => entry.adapters.sdk === entry.physicalSupported));
  assert.ok(G1_COMMANDS.every((entry) => entry.adapters.webRtc === false));
  assert.equal(G1_NOMINAL_STEP_METERS, 0.345);
  const armPreset = G1_COMMANDS.find((entry) => entry.method === 'arm_action');
  assert.equal(armPreset.physicalSupported, true);
  assert.equal(armPreset.args[0].choices.length, 14);
  assert.equal(blocks.filter((block) => block.armPreset).length, 14);
  assert.throws(() => parseG1Program('robot.arm_action("heart")'), /must be one of/);
  assert.throws(() => parseG1Program('robot.arm_action("right heart")'), /must be one of/);
  assert.ok(!blocks.some((block) => block.type === armPreset.blockType));
  assert.equal(
    blocks.find((block) => block.armPreset === 'hands up').codeTemplate,
    'robot.arm_action("hands up")\n',
  );
  assert.ok(!blocks.some((block) => block.type === G1_COMMANDS.find((entry) => entry.method === 'simulate_arm_action').blockType));
  assert.match(armPreset.description, /Stop cannot cancel an arm preset/);
  assert.match(armPreset.description, /recorded action runtime plus 20 seconds.*Release Arm/);
  assert.match(G1_EXECUTABLE_COMMANDS.find((command) => command.method === 'playstop').description, /placeholder app name, not a sound/);
  assert.equal(
    blocks.find((block) => block.type === 'g1_command_arm_action_hands_up').tooltip.startsWith('Raise both hands.'),
    true,
  );
  assert.equal(
    getG1BlocklyCommandBlocks(G1_COMMANDS).find((block) => block.type === 'g1_command_waveleft').tooltip.endsWith('This action is only available in the simulator.'),
    true,
  );
});

test('Legacy arm prompts select only one published arm motion and reject unapproved or mixed requests', () => {
  const sharedMotions = [{
    id: 'sm_0123456789abcdef0123456789abcdef',
    name: 'High wave left',
    controller_version: 'legacy',
    arm_workspace: { keyframes: [], ending: {} },
  }];
  const matched = compileLegacyApprovedMotionPrompt('Please wave left high', sharedMotions);
  assert.equal(matched.code, `robot.shared_motion("${sharedMotions[0].id}")`);
  assert.equal(compileLegacyApprovedMotionPrompt('Wave left high', []).code, '');
  assert.match(
    compileLegacyApprovedMotionPrompt('Walk forward and wave left high', sharedMotions).unknown[0],
    /run on their own/,
  );
  assert.equal(compileLegacyApprovedMotionPrompt('Walk forward 3 steps'), null);
});

test('Legacy vision matching emits only an existing approved shared-motion reference', () => {
  const motion = {
    id: 'sm_0123456789abcdef0123456789abcdef',
    name: 'High wave left',
    controller_version: 'legacy',
    arm_workspace: { keyframes: [], ending: {} },
  };
  const matched = compileLegacyVisionMotion('duet.wave_left("high", 1)', [motion]);
  assert.equal(matched.code, `robot.shared_motion("${motion.id}")`);
  assert.equal(matched.observed_action_count, 1);
  assert.match(compileLegacyVisionMotion('duet.wave_left("high", 1)', []).unknown[0], /No approved Legacy/);
  assert.equal(compileLegacyVisionMotion('duet.reset_arms()', [motion]).code, '');
});

test('Legacy shared-motion calls parse as stable references for Blockly and IDE previews', () => {
  const parsed = parseG1Program('robot.shared_motion("sm_0123456789abcdef")');
  assert.equal(parsed[0].method, 'shared_motion');
  assert.deepEqual(parsed[0].values, ['sm_0123456789abcdef']);
  assert.equal(parsed[0].code, 'robot.shared_motion("sm_0123456789abcdef")');
  assert.throws(() => parseG1Program('robot.shared_motion(name)'), /quoted string/);
});

test('published arm-motion blocks parse as approved workspace references', () => {
  assert.deepEqual(
    parseG1Program('robot.arm_motion("arm-motion-id")')[0],
    {
      type: 'command',
      method: 'arm_motion',
      values: ['arm-motion-id'],
      code: 'robot.arm_motion("arm-motion-id")',
    },
  );
  assert.throws(() => parseG1Program('robot.arm_motion(workspace_id)'), /quoted string/);
  assert.throws(() => parseG1Program('robot.arm_motion("invalid id")'), /Arm motion ID is invalid/);
});

test('published poses and gestures parse with bounded speed and duration options', () => {
  assert.deepEqual(
    parseG1Program('robot.pose("arm-motion-id", 2.5, 3)')[0],
    {
      type: 'command',
      method: 'pose',
      values: ['arm-motion-id', 2.5, 3],
      code: 'robot.pose("arm-motion-id", 2.5, 3)',
    },
  );
  assert.deepEqual(
    parseG1Program('robot.gesture_for("gesture-id", 4, 30)')[0].values,
    ['gesture-id', 4, 30],
  );
  assert.deepEqual(
    parseG1Program('robot.gesture_for_finish("gesture-id", 4, 3)')[0].values,
    ['gesture-id', 4, 3],
  );
  assert.deepEqual(
    parseG1Program('robot.gesture("gesture-id", 3)')[0],
    {
      type: 'command',
      method: 'gesture',
      values: ['gesture-id', 1, 3],
      code: 'robot.gesture("gesture-id", 1, 3)',
    },
  );
  assert.deepEqual(
    parseG1Program('robot.gesture("gesture-id", 4, 3)')[0].values,
    ['gesture-id', 4, 3],
  );
  for (const cycles of [0, 1.5, 21]) {
    assert.throws(
      () => parseG1Program(`robot.gesture("gesture-id", ${cycles}, 3)`),
      /cycle count must be an integer from 1 to 20/,
    );
  }
  for (const method of ['gesture_while_stop', 'gesture_while_finish']) {
    assert.throws(() => parseG1Program(`robot.${method}("gesture-id", 3)`), /inside with robot.concurrent/);
    assert.equal(
      parseG1Program(
        `with robot.concurrent():\n    robot.${method}("gesture-id", 3)\n    robot.walktime(1)`,
      )[0].actions[0].method,
      method,
    );
  }
  assert.throws(() => parseG1Program('robot.gesture("gesture-id", 30.1)'), /no greater than 30/);
  assert.throws(() => parseG1Program('robot.gesture_for("gesture-id", 0, 3)'), /0.01 to 3600/);
  assert.throws(() => parseG1Program('robot.pose_while("pose-id")'), /inside with robot.concurrent/);
  assert.equal(
    parseG1Program(
      'with robot.concurrent():\n'
        + '    robot.pose_while("pose-id")\n'
        + '    robot.walktime(1)',
    )[0].actions[0].method,
    'pose_while',
  );
});

test('all executable Blockly command blocks instantiate successfully', () => {
  const blocks = getG1BlocklyCommandBlocks(G1_EXECUTABLE_COMMANDS);
  const definitions = blocks.map((block) => {
    const definition = { ...block };
    delete definition.codeTemplate;
    delete definition.stringFields;
    delete definition.category;
    delete definition.armPreset;
    return definition;
  });
  Blockly.common.defineBlocksWithJsonArray(definitions);
  const workspace = new Blockly.Workspace();

  try {
    blocks.forEach(({ type }) => workspace.newBlock(type));
  } finally {
    workspace.dispose();
  }
});

test('G1 program parser normalizes commands, clamps numbers, and expands loops', () => {
  const nodes = parseG1Program('robot.walk(99)\nfor _ in range(2):\n    robot.turn("left")\n');
  assert.equal(nodes[0].code, 'robot.walk(20)');
  assert.equal(nodes[1].times, 2);
  assert.equal(nodes[1].body[0].code, 'robot.turn("left", 90)');
  assert.equal(flattenG1Commands(nodes).length, 3);
});

test('sidestep Blockly block and IDE command support a bounded step count', () => {
  const command = G1_COMMANDS.find((entry) => entry.method === 'sidestep');
  const [block] = getG1BlocklyCommandBlocks([command]);
  assert.equal(block.message0, 'Sidestep %1 for %2 steps');
  assert.equal(block.codeTemplate, 'robot.sidestep("{{DIRECTION}}", {{STEPS}})\n');
  assert.deepEqual(
    [block.args0[1].value, block.args0[1].min, block.args0[1].max, block.args0[1].precision],
    [1, 1, 20, 1],
  );

  for (const direction of ['left', 'right']) {
    const code = `robot.sidestep("${direction}", 3)`;
    const [node] = parseG1Program(code);
    assert.deepEqual(node.values, [direction, 3]);
    assert.equal(node.code, code);
    assert.equal(formatG1Program([node]), code);
  }
  assert.deepEqual(parseG1Program('robot.sidestep("left")')[0].values, ['left', 1]);
  assert.throws(() => parseG1Program('robot.sidestep("right", 1.5)'), /integer/);
});

test('wait command is bounded, included in the IDE catalog, and previews its full duration', () => {
  const waitCommand = G1_COMMANDS.find((command) => command.method === 'wait');
  const [waitBlock] = getG1BlocklyCommandBlocks([waitCommand]);
  assert.equal(waitBlock.message0, 'Wait for %1 seconds');
  assert.deepEqual(
    [waitBlock.args0[0].value, waitBlock.args0[0].min, waitBlock.args0[0].max, waitBlock.args0[0].precision],
    [1, 1, 20, 1],
  );
  assert.throws(() => parseG1Program('robot.wait(0.1)'), /integer/);
  assert.equal(parseG1Program('robot.wait(1)')[0].values[0], 1);
  assert.equal(parseG1Program('robot.wait(2)')[0].code, 'robot.wait(2)');
  assert.equal(parseG1Program('robot.wait(2);')[0].code, 'robot.wait(2)');
  assert.equal(parseG1Program('robot.wait(20)')[0].values[0], 20);
  assert.equal(parseG1Program('robot.wait(99)')[0].code, 'robot.wait(20)');
  assert.throws(() => parseG1Program('robot.wait(1.1)'), /integer/);
  const frames = buildG1SimulationFrames('robot.wait(2)');
  assert.ok(Math.abs(frames.at(-1).time - 2) < 1e-9);
  assert.equal(frames.at(-1).actions.length, 1);
  assert.equal(frames.at(-1).actions[0].label, 'Wait');
});

test('all step-count Blocks use a whole-number range of 1 through 20', () => {
  for (const method of ['walk', 'backward', 'slowwalk', 'fastwalk']) {
    const [block] = getG1BlocklyCommandBlocks([G1_COMMANDS.find((entry) => entry.method === method)]);
    assert.deepEqual([block.args0[0].min, block.args0[0].max, block.args0[0].precision], [1, 20, 1]);
    assert.equal(parseG1Program(`robot.${method}(20)`)[0].values[0], 20);
    assert.throws(() => parseG1Program(`robot.${method}(1.5)`), /integer/);
    assert.equal(parseG1Program(`robot.${method}(99)`)[0].values[0], 20);
  }
});

test('G1 program formatter preserves executable loop structure', () => {
  const nodes = parseG1Program('for _ in range(2):\n    robot.waveleft("high")\n');
  assert.equal(formatG1Program(nodes), 'for _ in range(2):\n    robot.waveleft("high")');
});

test('distance conditions preserve if/then and if/then/else branches in IDE code', () => {
  const code = [
    'if robot.front_distance_m() < 1.25:',
    '    robot.walk(2)',
    'else:',
    '    robot.turn("left", 90)',
  ].join('\n');
  const nodes = parseG1Program(code);

  assert.equal(nodes[0].type, 'condition');
  assert.equal(nodes[0].sensor, 'front_distance_m');
  assert.equal(nodes[0].operator, '<');
  assert.equal(nodes[0].threshold, 1.25);
  assert.equal(nodes[0].then[0].method, 'walk');
  assert.equal(nodes[0].else[0].method, 'turn');
  assert.equal(formatG1Program(nodes), code);
  assert.throws(() => flattenG1Commands(nodes), /cannot be flattened without sensor data/);
});

test('distance conditions support nested branches and bounds without flattening their logic', () => {
  const nodes = parseG1Program(
    'for _ in range(2):\n'
    + '    if robot.front_distance_m() <= 0.5:\n'
    + '        robot.walktime(0.2)\n'
    + '    else:\n'
    + '        robot.turn("right", 45)',
  );
  assert.equal(nodes[0].type, 'repeat');
  assert.equal(nodes[0].times, 2);
  assert.equal(nodes[0].body[0].type, 'condition');
  assert.equal(formatG1Program(nodes).includes('else:'), true);
  assert.throws(
    () => parseG1Program('if robot.front_distance_m() < 0.01:\n    robot.walk(1)'),
    /between 0.1 and 40 meters/,
  );
  assert.doesNotThrow(() => parseG1Program(
    'if robot.front_distance_m() < 40:\n    robot.walk(1)',
  ));
  assert.throws(
    () => parseG1Program('if robot.front_distance_m() < 1:\n    robot.walk(1)\nelse:\n    '),
    /no body/,
  );
});

test('rear distance conditions round-trip through the same structured parser', () => {
  const code = 'if robot.rear_distance_m() < 0.8:\n'
    + '    robot.backward(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)';
  const [node] = parseG1Program(code);
  assert.equal(node.sensor, 'rear_distance_m');
  assert.equal(node.then[0].method, 'backward');
  assert.equal(formatG1Program([node]), code);
  assert.ok(getG1BlocklyConditionBlocks().some((block) => block.type === 'g1_rear_distance_m'));
});

test('Boolean variables preserve if/then/else branches and select the same simulation branch', () => {
  const code = 'obstacle_detected = True\n'
    + 'if obstacle_detected:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)';
  const nodes = parseG1Program(code);
  const frames = buildG1SimulationFrames(code);

  assert.deepEqual(nodes.map((node) => node.type), ['boolean_assignment', 'condition']);
  assert.equal(nodes[0].name, 'obstacle_detected');
  assert.equal(nodes[0].value, true);
  assert.equal(nodes[1].variable, 'obstacle_detected');
  assert.equal(formatG1Program(nodes), code);
  assert.ok(frames.at(-1).x > 0.3);
  assert.equal(frames.at(-1).heading, 0);
  assert.ok(frames.some((frame) => frame.timeline.some((entry) => (
    entry.summary === 'obstacle_detected is true → then'
  ))));

  const falseFrames = buildG1SimulationFrames(code.replace('= True', '= False'));
  assert.equal(falseFrames.at(-1).heading, 90);
  assert.throws(() => parseG1Program('if obstacle_detected:\n    robot.stand()'), /before it is assigned/);
});

test('distance condition Blockly value block is a numeric expression', () => {
  const [distanceBlock] = getG1BlocklyConditionBlocks();
  const definition = { ...distanceBlock };
  delete definition.codeTemplate;
  Blockly.common.defineBlocksWithJsonArray([definition]);
  const workspace = new Blockly.Workspace();
  try {
    const condition = workspace.newBlock('controls_if');
    const comparison = workspace.newBlock('logic_compare');
    const sensor = workspace.newBlock('g1_front_distance_m');
    const threshold = workspace.newBlock('math_number');
    comparison.setFieldValue('LT', 'OP');
    threshold.setFieldValue('1', 'NUM');
    condition.getInput('IF0').connection.connect(comparison.outputConnection);
    comparison.getInput('A').connection.connect(sensor.outputConnection);
    comparison.getInput('B').connection.connect(threshold.outputConnection);
    assert.ok(condition.getInput('DO0'));
    assert.equal(sensor.outputConnection.getCheck().includes('Number'), true);

    pythonGenerator.forBlock.g1_front_distance_m = () => ['robot.front_distance_m()', pythonGenerator.ORDER_ATOMIC];
    const generated = pythonGenerator.workspaceToCode(workspace);
    assert.match(generated, /robot\.front_distance_m\(\)\s*<\s*1/);
  } finally {
    workspace.dispose();
  }
});

test('Blockly Boolean variables generate literal assignments and branching conditions', () => {
  const workspace = new Blockly.Workspace();
  const variable = workspace.getVariableMap().createVariable('obstacle_detected');
  try {
    const assignment = workspace.newBlock('variables_set');
    assignment.setFieldValue(variable.getId(), 'VAR');
    const value = workspace.newBlock('logic_boolean');
    value.setFieldValue('TRUE', 'BOOL');
    assignment.getInput('VALUE').connection.connect(value.outputConnection);

    const condition = workspace.newBlock('controls_if');
    const variableRead = workspace.newBlock('variables_get');
    variableRead.setFieldValue(variable.getId(), 'VAR');
    condition.getInput('IF0').connection.connect(variableRead.outputConnection);
    assignment.nextConnection.connect(condition.previousConnection);

    const generated = pythonGenerator.workspaceToCode(workspace);
    assert.match(generated, /obstacle_detected\s*=\s*True/);
    assert.match(generated, /if\s+obstacle_detected\s*:/);
  } finally {
    workspace.dispose();
  }
});

test('Blockly True and False conditions generate Python and select the matching simulation branch', () => {
  const workspace = new Blockly.Workspace();
  try {
    const condition = workspace.newBlock('controls_if');
    const value = workspace.newBlock('logic_boolean');
    value.setFieldValue('TRUE', 'BOOL');
    condition.getInput('IF0').connection.connect(value.outputConnection);
    const generated = pythonGenerator.workspaceToCode(workspace);
    assert.match(generated, /if True\s*:/);
  } finally {
    workspace.dispose();
  }

  const trueCode = 'if True:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)';
  const [trueCondition] = parseG1Program(trueCode);
  assert.equal(trueCondition.value, true);
  assert.equal(formatG1Program([trueCondition]), trueCode);
  assert.ok(buildG1SimulationFrames(trueCode).at(-1).x > 0.3);

  const falseCode = trueCode.replace('True', 'False');
  const [falseCondition] = parseG1Program(falseCode);
  assert.equal(falseCondition.value, false);
  assert.equal(formatG1Program([falseCondition]), falseCode);
  assert.equal(buildG1SimulationFrames(falseCode).at(-1).heading, 90);
});

test('simulator applies the selected number of left and right sidesteps', () => {
  const left = buildG1SimulationFrames('robot.sidestep("left", 3)').at(-1);
  const right = buildG1SimulationFrames('robot.sidestep("right", 2)').at(-1);
  assert.ok(Math.abs(left.y - 3 * G1_NOMINAL_STEP_METERS) < 1e-9);
  assert.ok(Math.abs(
    left.time - (3 * G1_NOMINAL_STEP_METERS) / G1_NOMINAL_LATERAL_METERS_PER_SECOND,
  ) < 1e-9);
  assert.ok(Math.abs(right.y + 2 * G1_NOMINAL_STEP_METERS) < 1e-9);
  assert.ok(Math.abs(
    right.time - (2 * G1_NOMINAL_STEP_METERS) / G1_NOMINAL_LATERAL_METERS_PER_SECOND,
  ) < 1e-9);
});

test('simulator selects the near-obstacle branch from the forward sector', () => {
  const frames = buildG1SimulationFrames(
    'if robot.front_distance_m() < 1:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)',
    { obstacles: [{ id: 'near', x: 0.8, y: 0, radius: 0.1 }] },
  );
  const finalFrame = frames.at(-1);
  assert.ok(finalFrame.x > 0.3);
  assert.equal(finalFrame.heading, 0);
  assert.match(finalFrame.timeline[0].summary, /0\.70 m < 1 m → then/);
});

test('simulator selects else for out-of-sector or missing obstacles', () => {
  const program = 'if robot.front_distance_m() < 1:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)';
  const sideObstacle = buildG1SimulationFrames(program, {
    obstacles: [{ id: 'side', x: 1, y: 2, radius: 0 }],
  });
  const noObstacle = buildG1SimulationFrames(program, { obstacles: [] });
  assert.equal(sideObstacle.at(-1).heading, 90);
  assert.equal(noObstacle.at(-1).heading, 90);
  assert.match(noObstacle[1].timeline[0].summary, /40\.00 m < 1 m → else/);
});

test('simulator evaluates rear obstacle distance behind the robot', () => {
  const frames = buildG1SimulationFrames(
    'if robot.rear_distance_m() < 1:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)',
    { obstacles: [{ id: 'rear', x: -0.8, y: 0, radius: 0.1 }] },
  );
  assert.ok(frames.at(-1).x > 0.3);
  assert.equal(frames.at(-1).heading, 0);
  assert.match(frames[1].timeline[0].summary, /Nearest rear obstacle: 0\.70 m < 1 m → then/);
});

test('G1 parser reads Blockly Python formatting and semicolon-terminated commands', () => {
  const nodes = parseG1Program('for count in range(2):\n  robot.walk(3);\n');
  assert.equal(nodes[0].times, 2);
  assert.equal(nodes[0].body[0].code, 'robot.walk(3)');
});

test('G1 parser reads multiple student IDE lines and nested repeat blocks', () => {
  const nodes = parseG1Program(
    'robot.walk(2)\n'
    + 'for _ in range(3):\n'
    + '    robot.turn("left", 90)\n'
    + '    robot.backward(1)\n'
    + 'robot.stand()\n',
  );
  assert.deepEqual(nodes.map((node) => node.type), ['command', 'repeat', 'command']);
  assert.equal(nodes[0].code, 'robot.walk(2)');
  assert.equal(nodes[1].times, 3);
  assert.deepEqual(nodes[1].body.map(({ code }) => code), ['robot.turn("left", 90)', 'robot.backward(1)']);
  assert.equal(nodes[2].code, 'robot.stand()');
});

test('Legacy concurrent blocks allow one arm and one locomotion command and round-trip', () => {
  const code = 'with robot.concurrent():\n'
    + '    robot.shared_motion("sm_0123456789abcdef")\n'
    + '    robot.walktime(1.5)';
  const nodes = parseG1Program(code);

  assert.equal(nodes[0].type, 'concurrent');
  assert.deepEqual(nodes[0].actions.map(({ method }) => method), ['shared_motion', 'walktime']);
  assert.equal(formatG1Program(nodes), code);
  assert.throws(() => flattenG1Commands(nodes), /cannot be flattened without losing their timing/);
  assert.equal(getG1BlocklyConcurrentBlock().type, 'g1_concurrent_action');
});

test('Legacy concurrent blocks reject duplicate movement lanes and posture commands', () => {
  for (const code of [
    'with robot.concurrent():\n    robot.walk(1)\n    robot.turn("left", 90)',
    'with robot.concurrent():\n    robot.arm_action("clap")\n    robot.hold_arm("hands up", 1)',
    'with robot.concurrent():\n    robot.stand()\n    robot.walk(1)',
    'with robot.concurrent():\n    robot.walk(1)\n    robot.say("Hello", 1)\n    robot.wait(1)',
  ]) {
    assert.throws(() => parseG1Program(code));
  }
});

test('G1 posture commands parse and preview distinct simulator transitions', () => {
  const methods = ['squat_to_stand', 'lie_to_stand', 'stand_to_squat'];
  methods.forEach((method) => {
    assert.equal(parseG1Program(`robot.${method}()`)[0].code, `robot.${method}()`);
    const frames = buildG1SimulationFrames(`robot.${method}()`);
    assert.equal(frames.at(-1).actions.at(-1).label, {
      squat_to_stand: 'Squat to stand',
      lie_to_stand: 'Lie to stand',
      stand_to_squat: 'Stand to squat',
    }[method]);
  });

  const squat = buildG1SimulationFrames('robot.stand_to_squat()').at(-1);
  assert.equal(squat.joints.left_knee_joint, 105);
  assert.equal(squat.torsoPitch, 16);
  const standing = buildG1SimulationFrames('robot.squat_to_stand()').at(-1);
  assert.equal(standing.torsoPitch, 0);
});

test('G1 parser safely normalizes SDK diagnostics and audio arguments', () => {
  const nodes = parseG1Program(
    'robot.say("Hello, \\"G1\\"!", 1)\n'
    + 'robot.setvolume(120)\n'
    + 'robot.led(10, 20, 300)\n'
    + 'robot.playstop("classroom-audio")\n'
    + 'robot.getactions()\n',
  );
  assert.deepEqual(nodes.map(({ method, values, code }) => ({ method, values, code })), [
    { method: 'say', values: ['Hello, "G1"!', 1], code: 'robot.say("Hello, \\"G1\\"!", 1)' },
    { method: 'setvolume', values: [100], code: 'robot.setvolume(100)' },
    { method: 'led', values: [10, 20, 255], code: 'robot.led(10, 20, 255)' },
    { method: 'playstop', values: ['classroom-audio'], code: 'robot.playstop("classroom-audio")' },
    { method: 'getactions', values: [], code: 'robot.getactions()' },
  ]);
  assert.throws(() => parseG1Program(`robot.say("${'a'.repeat(121)}", 1)`), /printable characters/);
  assert.throws(() => parseG1Program('robot.say("hello", 2)'), /speaker must be one of 0, 1/);
});

test('G1 program parser rejects unknown commands and loop counts outside safe limits', () => {
  assert.throws(() => parseG1Program('robot.moveTo(1, 2)'), /Unknown robot command/);
  assert.equal(parseG1Program('for _ in range(20):\n    robot.stand()')[0].times, 20);
  assert.throws(() => parseG1Program('for _ in range(21):\n    robot.stand()'), /between 1 and 20/);
  assert.equal(parseG1Program('robot.stand()\n'.repeat(400)).length, 400);
  assert.throws(
    () => parseG1Program('robot.stand()\n'.repeat(401)),
    /at most 400 expanded commands/,
  );
});

test('prompt output uses only shared catalog commands', () => {
  const result = compileMotionPrompt('Walk backward for 2 seconds, turn right 45 degrees, and wave high');
  assert.match(result.code, /robot\.backwardtime\(2\)/);
  assert.match(result.code, /robot\.turn\("right", 45\)/);
  assert.match(result.code, /robot\.waveleft\("high"\)/);
  assert.doesNotThrow(() => parseG1Program(result.code));

  const longerSteps = compileMotionPrompt('Walk forward 18 steps');
  assert.match(longerSteps.code, /robot\.walk\(18\)/);
  assert.doesNotThrow(() => parseG1Program(longerSteps.code));
});

test('simulation expands the same bounded IDE loop syntax', () => {
  const finalFrame = buildG1SimulationFrames('for _ in range(0, 2):\n    robot.walk(1)').at(-1);
  assert.ok(Math.abs(finalFrame.x - 2 * G1_NOMINAL_STEP_METERS) < 1e-9);
});

test('legacy held gestures allow other actions but reject overlapping gestures', () => {
  assert.throws(() => parseG1Program(
    'robot.arm_action("hands up")\n'
    + 'robot.walk(2)\n'
    + 'robot.arm_action("reject")',
  ), /gesture is still active/);
  assert.throws(() => parseG1Program(
    'with robot.concurrent():\n'
    + '    robot.arm_action("hands up")\n'
    + '    robot.walktime(3)\n'
    + 'robot.arm_action("reject")',
  ), /gesture is still active/);
  assert.throws(() => parseG1Program(
    'robot.arm_action("hands up")\n'
    + 'robot.arm_action("release arm")',
  ), /cannot run during that 20-second hold/);
  assert.doesNotThrow(() => parseG1Program(
    'robot.arm_action("hands up")\n'
    + 'for _ in range(2):\n'
    + '    robot.wait(10)\n'
    + 'robot.arm_action("reject")',
  ));
  assert.doesNotThrow(() => parseG1Program(
    'robot.arm_action("hands up")\n'
    + 'for _ in range(2):\n'
    + '    robot.wait(10)\n'
    + 'robot.arm_action("release arm")\n'
    + 'robot.arm_action("reject")',
  ));
  assert.doesNotThrow(() => parseG1Program(
    'robot.arm_action("clap")\n'
    + 'robot.arm_action("hands up")',
  ));
  assert.throws(
    () => parseG1Program(
      'robot.hold_arm("hands up", 3)\n'
      + 'robot.arm_action("reject")',
    ),
    /intentionally held/,
  );
  assert.throws(
    () => parseG1Program(
      'robot.hold_arm("hands up", 3)\n'
      + 'if robot.front_distance_m() < 1:\n'
      + '    robot.arm_action("release arm")\n'
      + 'else:\n'
      + '    robot.walk(1)\n'
      + 'robot.arm_action("reject")',
    ),
    /intentionally held/,
  );
  const conflictPreview = buildG1SimulationFrames(
    'robot.arm_action("hands up")\n'
    + 'robot.arm_action("reject")',
  );
  assert.equal(conflictPreview[0].status, 'Invalid arm sequence');
  assert.match(conflictPreview[0].actions[0].summary, /gesture is still active/);
});

test('legacy simulator runs non-gesture actions during the held-pose return delay', () => {
  const frames = buildG1SimulationFrames(
    'robot.arm_action("hands up")\n'
    + 'robot.wait(2)',
  );
  const waitFrames = frames.filter((frame) => frame.actions.at(-1)?.label === 'Wait');
  const releaseFrame = frames.find((frame) => frame.actions.at(-1)?.label === 'Release Arm');

  assert.ok(waitFrames.length > 0, 'the wait should proceed while the arms remain held');
  assert.ok(releaseFrame, 'the simulator should return the arms after the held-pose delay');
  assert.ok(waitFrames[0].time < releaseFrame.time, 'the wait should start before the automatic arm return');
});

test('legacy arm presets replay measured trajectories and explicit release recordings', () => {
  const frames = buildG1SimulationFrames('robot.arm_action("hands up")');
  const pairedFrames = buildG1SimulationFrames(
    'robot.arm_action("hands up")\n'
    + 'for _ in range(2):\n'
    + '    robot.wait(10)\n'
    + 'robot.arm_action("release arm")',
  );
  const firstRecordedFrame = pairedFrames[1];
  const heldPoseFrame = pairedFrames.find((frame) => frame.time >= 3.5);
  const finalFrame = frames.at(-1);
  const measuredMotionFrame = frames.find((frame) => (
    frame.actions.at(-1)?.summary.includes('Measured legacy SDK motion')
  ));
  const recordedActionRuntime = recordedMotions.recordings.find((recording) => (
    recording.command === 'robot.arm_action("hands up")'
  )).frames.at(-1).time_s;
  const pairedFinalFrame = pairedFrames.at(-1);
  const catalog = getDuetArmCatalog();

  assert.equal(finalFrame.actions.at(-1).label, 'Release Arm');
  assert.match(measuredMotionFrame.actions.at(-1).summary, /46 samples/);
  assert.ok(
    finalFrame.time >= recordedActionRuntime + 20,
    'a held legacy preset should remain posed for 20 seconds after its measured motion',
  );
  catalog.jointOrder.forEach((joint) => {
    assert.equal(finalFrame.joints[joint], 0, `the gesture should finish with ${joint} down`);
  });
  assert.ok(heldPoseFrame, 'the paired capture should include the held pose');
  assert.equal(pairedFinalFrame.actions.at(-1).label, 'Arm preset preview: release arm');
  assert.ok(
    pairedFinalFrame.time > recordedActionRuntime,
    'the paired recording should preserve its measured release interval',
  );
  assert.ok(catalog.jointOrder.some((joint) => (
    Math.abs(Number(heldPoseFrame.joints[joint]) - Number(firstRecordedFrame.joints[joint])) > 20
  )), 'the paired recording should hold a raised pose before release');
  catalog.jointOrder.forEach((joint) => {
    assert.equal(pairedFinalFrame.joints[joint], 0, `the paired recording should return ${joint} to neutral`);
  });

  const presets = G1_COMMANDS.find((entry) => entry.method === 'arm_action').args[0].choices;
  presets.forEach(([, preset]) => {
    const presetProgram = parseG1Program(`robot.arm_action(${JSON.stringify(preset)})`);
    assert.deepEqual(presetProgram.map(({ values }) => values[0]), [preset]);

    const presetFrames = buildG1SimulationFrames(`robot.arm_action(${JSON.stringify(preset)})`);
    const presetPose = presetFrames.find((frame) => frame.time > 0)?.joints;
    assert.ok(presetPose, `${preset} should preview its first pose`);
    if (preset === 'release arm') {
      assert.ok(presetFrames.at(-1).time > 0, 'release arm should retain its simulator transition');
    } else {
      assert.ok(
        presetFrames.at(-1).actions.some(({ summary }) => /Measured legacy SDK motion/.test(summary)),
        `${preset} should preview its measured legacy action`,
      );
      assert.ok(presetFrames.at(-1).time > 2, `${preset} should use the measured recording duration`);
      if (LEGACY_ARM_ACTIONS_THAT_HOLD.has(preset)) {
        const releaseFrameIndex = presetFrames.findIndex((frame) => (
          frame.actions.at(-1)?.label === 'Release Arm'
        ));
        const actionRuntime = recordedMotions.recordings.find((recording) => (
          recording.command === `robot.arm_action(${JSON.stringify(preset)})`
        )).frames.at(-1).time_s;
        assert.ok(releaseFrameIndex > 0, `${preset} should animate its return to the down pose`);
        assert.ok(
          presetFrames[releaseFrameIndex].time - actionRuntime >= 20,
          `${preset} should stay in its final pose for 20 seconds after the recorded action`,
        );
        G1_MESH_ARM_JOINT_NAMES.forEach((joint) => {
          assert.equal(presetFrames.at(-1).joints[joint], 0, `${preset} should end with ${joint} down`);
        });
      }
    }
    presetFrames.forEach(({ joints }) => {
      assert.equal(Object.keys(joints).length, 23, `${preset} frame uses exactly 23 joint states`);
      G1_MESH_ARM_JOINT_NAMES.forEach((joint) => {
        assert.ok(Object.hasOwn(joints, joint), `${preset} frame includes ${joint}`);
        assert.ok(Number.isFinite(Number(joints[joint])), `${preset} ${joint} stays finite`);
      });
    });
    for (const side of ['left', 'right']) {
      const elbow = presetPose[`${side}_elbow_joint`];
      if (elbow !== undefined) {
        assert.ok(elbow >= 0 && elbow <= 120, `${preset} ${side} elbow should use the G1 positive-flexion range`);
      }
    }
  });
});

test('legacy raise and wave motions animate catalog shoulder, elbow, and wrist targets', () => {
  const raised = buildG1SimulationFrames('robot.raiseleftarm("high")').at(-1).joints;
  const raiseTarget = getDuetArmPoseTarget('left_raise_high');
  const order = getDuetArmCatalog().jointOrder;
  order.slice(0, 5).forEach((joint, index) => {
    assert.ok(Math.abs(
      Number(raised[joint]) - raiseTarget[index] * 180 / Math.PI,
    ) < 0.01, `raise should target catalog joint ${joint}`);
  });
  assert.ok(raised.left_shoulder_roll_joint > 30, 'raised arm should move out from the torso');
  assert.ok(raised.left_elbow_joint > 40, 'raised arm should bend its elbow');

  const wave = buildG1SimulationFrames('robot.waveleft("high")');
  assert.ok(wave.some((frame) => Math.abs(frame.joints.left_wrist_roll_joint) > 20), 'wave should animate wrist roll');
  assert.ok(wave.at(-1).joints.left_shoulder_roll_joint > 30, 'wave should keep the shoulder out from the torso');
});

test('legacy face and high wave presets use the SDK right-arm side', () => {
  const faceWave = buildG1SimulationFrames('robot.arm_action("face wave")');
  const highWave = buildG1SimulationFrames('robot.arm_action("high wave")');
  const assertRightArmIsPrimary = (frames, action) => {
    const initial = frames[1].joints;
    const maxDelta = (joint) => Math.max(...frames.map((frame) => (
      Math.abs(Number(frame.joints[joint]) - Number(initial[joint]))
    )));
    assert.ok(maxDelta('right_wrist_roll_joint') > maxDelta('left_wrist_roll_joint'), `${action} moves the right wrist farther`);
    assert.ok(maxDelta('right_elbow_joint') > maxDelta('left_elbow_joint'), `${action} moves the right elbow farther`);
  };

  assertRightArmIsPrimary(faceWave, 'face wave');
  assertRightArmIsPrimary(highWave, 'high wave');
  assert.equal(faceWave.at(-1).actions.at(-1).label, 'Face Wave Legacy');
  assert.equal(highWave.at(-1).actions.at(-1).label, 'High Wave Legacy');
});

test('arm preset parsing preserves only explicitly requested releases', () => {
  const nodes = parseG1Program(
    'robot.arm_action("hands up")\n'
    + 'for _ in range(2):\n'
    + '    robot.wait(10)\n'
    + 'robot.arm_action("release arm")\n'
    + 'robot.arm_action("face wave")',
  );
  const armActions = [];
  const collect = (items) => items.forEach((item) => {
    if (item.type === 'repeat') collect(Array(item.times).fill(item.body).flat());
    else if (item.method === 'arm_action') armActions.push(item.values[0]);
  });
  collect(nodes);
  assert.deepEqual(armActions, ['hands up', 'release arm', 'face wave']);
  assert.equal(
    formatG1Program(nodes),
    'robot.arm_action("hands up")\n'
      + 'for _ in range(2):\n'
      + '    robot.wait(10)\n'
      + 'robot.arm_action("release arm")\n'
      + 'robot.arm_action("face wave")',
  );
});

test('timed arm pose block uses supported static presets and previews the requested hold time', () => {
  const program = parseG1Program('robot.hold_arm("hands up", 3)');
  assert.deepEqual(program[0].values, ['hands up', 3]);
  assert.equal(program[0].code, 'robot.hold_arm("hands up", 3)');

  const frames = buildG1SimulationFrames(program[0].code);
  assert.ok(Math.abs(frames.at(-1).time - 3.8) < 1e-9);
  const handsUp = getDuetArmPoseTarget('both_hands_up');
  getDuetArmCatalog().jointOrder.forEach((joint, index) => {
    assert.ok(Math.abs(
      Number(frames.at(-1).joints[joint]) - handsUp[index] * 180 / Math.PI,
    ) < 0.01, `hold arm should hold catalog joint ${joint}`);
  });
  assert.equal(frames.at(-1).actions.at(-1).label, 'Hold arm pose');

  for (const code of [
    'robot.hold_arm("release arm", 3)',
    'robot.hold_arm("clap", 3)',
    'robot.hold_arm("hands up")',
  ]) {
    assert.throws(() => parseG1Program(code));
  }
});

test('published Legacy arm shared motions preview the keyframes and retain the final pose', () => {
  const motion = {
    id: 'sm_0123456789abcdef0123456789abcdef',
    name: 'Approved arm motion',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'workspace-1',
      name: 'Approved arm motion',
      keyframes: [
        {
          target_rad: [0.2, 0.1, 0, 0.5, 0, 0.2, -0.1, 0, 0.5, 0],
          transition_seconds: 1,
          hold_seconds: 0.5,
        },
        {
          target_rad: [0.4, 0.1, 0, 0.7, 0, 0.4, -0.1, 0, 0.7, 0],
          transition_seconds: 1,
          hold_seconds: 0,
        },
      ],
      ending: { behavior: 'release_in_final' },
    },
  };
  const frames = buildG1SimulationFrames(
    `robot.shared_motion(${JSON.stringify(motion.id)})`,
    { sharedMotions: [motion] },
  );
  const target = motion.arm_workspace.keyframes[1].target_rad;
  const targetFrame = frames.find((frame) => (
    Math.abs(frame.joints.left_shoulder_pitch_joint - target[0] * 180 / Math.PI) < 0.01
  ));
  assert.ok(targetFrame);
  const finalFrame = frames.at(-1);
  assert.ok(Math.abs(
    finalFrame.joints.left_shoulder_pitch_joint
      - target[0] * 180 / Math.PI,
  ) < 0.01);
  assert.match(finalFrame.timeline.at(-1).summary, /Previewing the same approved Legacy target sequence/);
});

test('pose simulation honors its block hold and returns to the relaxed default', () => {
  const target = [...DEFAULT_ARM_POSE_RAD];
  target[0] += 0.6;
  const motion = {
    name: 'Approved pose',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'pose-workspace',
      motion_type: 'pose',
      keyframes: [{
        target_rad: target,
        transition_seconds: 0.2,
        hold_seconds: 1,
      }],
      return_transition_seconds: 0.2,
      ending: { behavior: 'release_in_final' },
    },
  };
  const frames = buildG1SimulationFrames(
    'robot.pose("pose-workspace", 2, 3)',
    { sharedMotions: [motion] },
  );
  assert.ok(Math.abs(
    frames.at(-1).joints.left_shoulder_pitch_joint
      - DEFAULT_ARM_POSE_RAD[0] * 180 / Math.PI,
  ) < 0.01);
  assert.match(frames.at(-1).timeline.at(-1).summary, /return to relaxed default/);
});

test('published arm-motion block previews its saved trajectory', () => {
  const target = [...DEFAULT_ARM_POSE_RAD];
  target[0] += 0.6;
  const motion = {
    name: 'Approved saved pose',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'saved-pose-workspace',
      motion_type: 'pose',
      keyframes: [{
        target_rad: target,
        transition_seconds: 0.2,
        hold_seconds: 0,
      }],
    },
  };
  const frames = buildG1SimulationFrames(
    'robot.arm_motion("saved-pose-workspace")',
    { sharedMotions: [motion] },
  );

  assert.ok(Math.abs(
    frames.at(-1).joints.left_shoulder_pitch_joint - target[0] * 180 / Math.PI,
  ) < 0.01);
  assert.match(frames.at(-1).timeline.at(-1).summary, /same approved Legacy target sequence/);
});

test('Run gesture plays its selected cycle count and returns to the relaxed default', () => {
  const firstTarget = [...DEFAULT_ARM_POSE_RAD];
  firstTarget[0] += 0.3;
  const secondTarget = [...DEFAULT_ARM_POSE_RAD];
  secondTarget[0] += 0.6;
  const motion = {
    name: 'Approved gesture',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'gesture-workspace',
      motion_type: 'gesture',
      gesture_repeat_ready: true,
      keyframes: [
        { target_rad: firstTarget, transition_seconds: 0.1, hold_seconds: 0 },
        { target_rad: secondTarget, transition_seconds: 0.1, hold_seconds: 0 },
      ],
      return_transition_seconds: 0.2,
      ending: { behavior: 'release_in_final' },
    },
  };
  const frames = buildG1SimulationFrames(
    'robot.gesture("gesture-workspace", 2, 3)',
    { sharedMotions: [motion] },
  );
  const firstTargetFrames = frames.filter((frame) => (
    Math.abs(frame.joints.left_shoulder_pitch_joint - firstTarget[0] * 180 / Math.PI) < 0.01
  ));
  assert.ok(firstTargetFrames.length >= 2);
  assert.ok(Math.abs(
    frames.at(-1).joints.left_shoulder_pitch_joint
      - DEFAULT_ARM_POSE_RAD[0] * 180 / Math.PI,
  ) < 0.01);
  assert.match(frames.at(-1).timeline.at(-1).summary, /return to relaxed default/);
});

test('timed finish gesture repeats through its duration and returns after a complete cycle', () => {
  const firstTarget = [...DEFAULT_ARM_POSE_RAD];
  firstTarget[0] += 0.3;
  const secondTarget = [...DEFAULT_ARM_POSE_RAD];
  secondTarget[0] += 0.6;
  const motion = {
    name: 'Approved gesture',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'gesture-workspace',
      motion_type: 'gesture',
      gesture_repeat_ready: true,
      keyframes: [
        { target_rad: firstTarget, transition_seconds: 0.1, hold_seconds: 0 },
        { target_rad: secondTarget, transition_seconds: 0.1, hold_seconds: 0 },
      ],
      return_transition_seconds: 0.2,
      ending: { behavior: 'release_in_final' },
    },
  };
  const frames = buildG1SimulationFrames(
    'robot.gesture_for_finish("gesture-workspace", 0.45, 3)',
    { sharedMotions: [motion] },
  );
  const firstTargetFrames = frames.filter((frame) => (
    Math.abs(frame.joints.left_shoulder_pitch_joint - firstTarget[0] * 180 / Math.PI) < 0.01
  ));
  assert.ok(firstTargetFrames.length >= 2);
  assert.ok(Math.abs(
    frames.at(-1).joints.left_shoulder_pitch_joint
      - DEFAULT_ARM_POSE_RAD[0] * 180 / Math.PI,
  ) < 0.01);
  assert.match(frames.at(-1).timeline.at(-1).summary, /return to relaxed default/);
});

test('gesture repeats are unavailable until the repeat cycle has been physically tested', () => {
  const firstTarget = [...DEFAULT_ARM_POSE_RAD];
  firstTarget[0] += 0.3;
  const secondTarget = [...DEFAULT_ARM_POSE_RAD];
  secondTarget[0] += 0.6;
  const motion = {
    name: 'Older approved gesture',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'old-gesture-workspace',
      motion_type: 'gesture',
      keyframes: [
        { target_rad: firstTarget, transition_seconds: 0.1, hold_seconds: 0 },
        { target_rad: secondTarget, transition_seconds: 0.1, hold_seconds: 0 },
      ],
      return_transition_seconds: 0.2,
      ending: { behavior: 'release_in_final' },
    },
  };
  assert.throws(
    () => buildG1SimulationFrames(
      'robot.gesture_for("old-gesture-workspace", 2, 3)',
      { sharedMotions: [motion] },
    ),
    /must be physically retested with its repeating cycle/,
  );
});

test('concurrent gesture stop policies match the other action duration', () => {
  const firstTarget = [...DEFAULT_ARM_POSE_RAD];
  firstTarget[0] += 0.3;
  const secondTarget = [...DEFAULT_ARM_POSE_RAD];
  secondTarget[0] += 0.6;
  const motion = {
    name: 'Approved gesture',
    controller_version: 'legacy',
    arm_workspace: {
      id: 'gesture-workspace',
      motion_type: 'gesture',
      gesture_repeat_ready: true,
      keyframes: [
        { target_rad: firstTarget, transition_seconds: 0.1, hold_seconds: 0 },
        { target_rad: secondTarget, transition_seconds: 0.1, hold_seconds: 0 },
      ],
      return_transition_seconds: 0.2,
      ending: { behavior: 'release_in_final' },
    },
  };
  const buildConcurrentPreview = (method) => buildG1SimulationFrames(
    'with robot.concurrent():\n'
      + `    robot.${method}("gesture-workspace", 3)\n`
      + '    robot.walktime(0.45)',
    { sharedMotions: [motion] },
  );
  const stopFrames = buildConcurrentPreview('gesture_while_stop');
  const finishFrames = buildConcurrentPreview('gesture_while_finish');
  assert.ok(finishFrames.at(-1).time > stopFrames.at(-1).time + 0.1);
  for (const frames of [stopFrames, finishFrames]) {
    assert.ok(Math.abs(
      frames.at(-1).joints.left_shoulder_pitch_joint
        - DEFAULT_ARM_POSE_RAD[0] * 180 / Math.PI,
    ) < 0.01);
  }
});
