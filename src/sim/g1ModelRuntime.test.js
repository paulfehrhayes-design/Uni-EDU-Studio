import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  flattenG1Commands,
  G1_COMMANDS,
  G1_NOMINAL_STEP_METERS,
  G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_FAST_STEP_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_FAST_WALK_SPEED_METERS_PER_SECOND,
  G1_FAST_STEP_STARTUP_DISTANCE_LOSS_METERS,
  G1_ESTIMATED_SIDESTEP_LEFT_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_SIDESTEP_RIGHT_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_SLOW_WALK_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_STEP_WALK_SPEED_METERS_PER_SECOND,
  G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND,
  parseG1Program,
} from './g1Commands.js';
import { parseG1Urdf, G1_MODEL_INFO } from './g1ModelRuntime.js';
import { buildG1SimulationFrames, buildPlannerMotionCommands, clampScenePoint, derivePlannerWaypointsFromCode, G1_MOTION_TEMPLATES, normalizePlannerMotionSegment } from './g1Edu23Env.js';

test('motion templates use only commands supported by the physical SDK adapter', () => {
  const commandsByMethod = new Map(G1_COMMANDS.map((command) => [command.method, command]));

  for (const template of G1_MOTION_TEMPLATES) {
    const commands = flattenG1Commands(parseG1Program(template.code));
    assert.ok(commands.length > 0, `${template.id} should contain a robot command`);
    for (const command of commands) {
      assert.equal(
        commandsByMethod.get(command.method)?.adapters.sdk,
        true,
        `${template.id} uses unsupported command ${command.method}`,
      );
    }
  }
});

test('G1 URDF defines the active robot structure used by the runtime', () => {
  const urdfText = readFileSync(new URL('../../g1_23dof.urdf.txt', import.meta.url), 'utf8');
  const modelData = parseG1Urdf(urdfText);

  assert.equal(modelData.jointCount, 23);
  assert.equal(modelData.allJoints.length, 32);
  assert.equal(modelData.links.length, 33);
  assert.deepEqual(modelData.joints.slice(0, 6), [
    'left_hip_pitch_joint',
    'left_hip_roll_joint',
    'left_hip_yaw_joint',
    'left_knee_joint',
    'left_ankle_pitch_joint',
    'left_ankle_roll_joint',
  ]);
  assert.deepEqual(G1_MODEL_INFO.joints.slice(0, 6), modelData.joints.slice(0, 6));
  assert.ok(modelData.joints.includes('waist_yaw_joint'));
  assert.ok(modelData.joints.includes('left_hip_pitch_joint'));
  assert.ok(modelData.joints.includes('right_wrist_roll_joint'));
  assert.ok(modelData.links.includes('pelvis'));
  assert.ok(modelData.links.includes('torso_link'));
  assert.ok(modelData.fixedJoints.includes('pelvis_contour_joint'));
  assert.ok(modelData.fixedJoints.includes('waist_yaw_fixed_joint'));
  assert.ok(modelData.allJoints.includes('head_joint'));
  assert.ok(!modelData.allJoints.includes('floating_base_joint'));
});

test('planner compiles waypoints into physical walk and turn primitives, not simulator-only coordinates', () => {
  const commands = buildPlannerMotionCommands([
    { id: 'start', x: 0, y: 0 },
    { id: 'diag', x: 10, y: 10 },
    { id: 'turn', x: 10, y: 0 },
  ]);

  assert.ok(commands.some((command) => command.startsWith('robot.walktime(')));
  assert.ok(commands.some((command) => command.startsWith('robot.turn(')));
  assert.ok(commands.every((command) => !command.includes('moveTo')));
});

test('planner simulation reaches fractional waypoint coordinates exactly', () => {
  const waypoints = [
    { id: 'first', x: 2.5, y: 1.25 },
    { id: 'target', x: 4.75, y: 3.5 },
  ];
  const code = buildPlannerMotionCommands(waypoints).join('\n');
  const finalFrame = buildG1SimulationFrames(code).at(-1);

  assert.deepEqual({ x: finalFrame.x, y: finalFrame.y }, { x: 4.75, y: 3.5 });
  assert.ok(finalFrame.path.some((point) => point.x === 2.5 && point.y === 1.25));
  assert.ok(finalFrame.path.some((point) => point.x === 4.75 && point.y === 3.5));
});

test('simulation movement reflects calibrated speeds and nominal step distances', () => {
  const scenarios = [
    { code: 'robot.walk(2)', distance: 0.69, seconds: 0.69 / G1_ESTIMATED_STEP_WALK_SPEED_METERS_PER_SECOND },
    { code: 'robot.backward(2)', distance: -0.69, seconds: 0.69 / G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND },
    { code: 'robot.slowwalk(2)', distance: 0.69, seconds: 0.69 / G1_ESTIMATED_SLOW_WALK_SPEED_METERS_PER_SECOND },
    {
      code: 'robot.fastwalk(2)',
      distance: 0.69,
      seconds: (0.69 + G1_FAST_STEP_STARTUP_DISTANCE_LOSS_METERS)
        / G1_ESTIMATED_FAST_STEP_SPEED_METERS_PER_SECOND,
    },
    { code: 'robot.walktime(2)', distance: 2 * G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND, seconds: 2 },
    { code: 'robot.backwardtime(2)', distance: -2 * G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND, seconds: 2 },
    { code: 'robot.slowwalktime(2)', distance: 2 * G1_ESTIMATED_SLOW_WALK_SPEED_METERS_PER_SECOND, seconds: 2 },
    { code: 'robot.fastwalktime(2)', distance: 2 * G1_ESTIMATED_FAST_WALK_SPEED_METERS_PER_SECOND, seconds: 2 },
  ];

  scenarios.forEach(({ code, distance, seconds }) => {
    const finalFrame = buildG1SimulationFrames(code).at(-1);
    assert.ok(Math.abs(finalFrame.x - distance) < 1e-9, `${code} distance should match the calibration estimate`);
    assert.ok(Math.abs(finalFrame.time - seconds) < 1e-9, `${code} duration should match the SDK estimate`);
  });
});

test('equal step counts predict reciprocal travel and calibrated durations', () => {
  assert.equal(G1_NOMINAL_STEP_METERS, 0.345);
  assert.equal(G1_ESTIMATED_STEP_WALK_SPEED_METERS_PER_SECOND, 0.30);
  for (const steps of [1, 3, 5, 20]) {
    const targetDistance = steps * G1_NOMINAL_STEP_METERS;
    const forward = buildG1SimulationFrames(`robot.walk(${steps})`).at(-1);
    const backward = buildG1SimulationFrames(`robot.backward(${steps})`).at(-1);
    const left = buildG1SimulationFrames(`robot.sidestep("left", ${steps})`).at(-1);
    const right = buildG1SimulationFrames(`robot.sidestep("right", ${steps})`).at(-1);

    assert.ok(Math.abs(forward.x - targetDistance) < 1e-9);
    assert.ok(Math.abs(backward.x + targetDistance) < 1e-9);
    assert.ok(Math.abs(left.y - targetDistance) < 1e-9);
    assert.ok(Math.abs(right.y + targetDistance) < 1e-9);
    assert.ok(Math.abs(forward.x + backward.x) < 1e-9);
    assert.ok(Math.abs(left.y + right.y) < 1e-9);
    assert.ok(Math.abs(
      forward.time - targetDistance / G1_ESTIMATED_STEP_WALK_SPEED_METERS_PER_SECOND,
    ) < 1e-9);
    assert.ok(Math.abs(
      backward.time - targetDistance / G1_ESTIMATED_BACKWARD_SPEED_METERS_PER_SECOND,
    ) < 1e-9);
    assert.ok(Math.abs(
      left.time - targetDistance / G1_ESTIMATED_SIDESTEP_LEFT_SPEED_METERS_PER_SECOND,
    ) < 1e-9);
    assert.ok(Math.abs(
      right.time - targetDistance / G1_ESTIMATED_SIDESTEP_RIGHT_SPEED_METERS_PER_SECOND,
    ) < 1e-9);

    const oppositeWalks = buildG1SimulationFrames(
      `robot.walk(${steps})\nrobot.backward(${steps})`,
    ).at(-1);
    const oppositeSidesteps = buildG1SimulationFrames(
      `robot.sidestep("left", ${steps})\nrobot.sidestep("right", ${steps})`,
    ).at(-1);
    assert.ok(Math.abs(oppositeWalks.x) < 1e-9);
    assert.ok(Math.abs(oppositeSidesteps.y) < 1e-9);
  }
});

test('legacy turns preserve requested degrees, direction, and calibrated duration at command bounds', () => {
  for (const degrees of [5, 15, 37.25, 45, 90, 180]) {
    for (const direction of ['left', 'right']) {
      const sign = direction === 'left' ? 1 : -1;
      const frame = buildG1SimulationFrames(`robot.turn("${direction}", ${degrees})`).at(-1);
      const expectedHeading = ((sign * degrees) % 360 + 360) % 360;

      assert.ok(Math.abs(frame.heading - expectedHeading) < 1e-9, `${direction} ${degrees}° heading`);
      assert.ok(
        Math.abs(frame.time - (degrees * Math.PI / 180) / 0.5) < 1e-9,
        `${direction} ${degrees}° duration`,
      );
    }
  }

  const around = buildG1SimulationFrames('robot.turn_around_180()').at(-1);
  assert.equal(around.heading, 180);
  assert.ok(Math.abs(around.time - Math.PI / 0.5) < 1e-9);
});

test('legacy turn aliases use the calibrated rate for angle and duration', () => {
  const left = buildG1SimulationFrames('robot.turnLeft(90)').at(-1);
  const right = buildG1SimulationFrames('robot.turnRight(90)').at(-1);

  assert.equal(left.heading, 90);
  assert.equal(right.heading, 270);
  assert.ok(Math.abs(left.time - Math.PI / 2 / 0.5) < 1e-9);
  assert.ok(Math.abs(right.time - Math.PI / 2 / 0.5) < 1e-9);
});

test('legacy sidestep distance and duration use direction-specific calibration estimates', () => {
  for (const [direction, sign, speed] of [
    ['left', 1, G1_ESTIMATED_SIDESTEP_LEFT_SPEED_METERS_PER_SECOND],
    ['right', -1, G1_ESTIMATED_SIDESTEP_RIGHT_SPEED_METERS_PER_SECOND],
  ]) {
    for (const steps of [1, 3]) {
      const frame = buildG1SimulationFrames(`robot.sidestep("${direction}", ${steps})`).at(-1);
      assert.ok(Math.abs(frame.x) < 1e-9);
      assert.ok(Math.abs(frame.y - sign * steps * G1_NOMINAL_STEP_METERS) < 1e-9);
      assert.ok(
        Math.abs(frame.time - (steps * G1_NOMINAL_STEP_METERS) / speed) < 1e-9,
      );
      assert.equal(frame.heading, 0);
    }
  }
});

test('simulator sequential turn composition and translation stay in meter-scale grid coordinates', () => {
  const oneMeterSeconds = 1 / G1_ESTIMATED_WALK_SPEED_METERS_PER_SECOND;
  const oneMeter = buildG1SimulationFrames(`robot.walktime(${oneMeterSeconds})`).at(-1);
  assert.ok(Math.abs(oneMeter.x - 1) < 1e-9);
  assert.ok(Math.abs(oneMeter.y) < 1e-9);

  const mixed = buildG1SimulationFrames(
    `robot.turn("left", 90)\nrobot.turn("right", 45)\nrobot.walktime(${oneMeterSeconds})`,
  ).at(-1);
  assert.ok(Math.abs(mixed.heading - 45) < 1e-9);
  assert.ok(Math.abs(mixed.x - Math.SQRT1_2) < 0.001);
  assert.ok(Math.abs(mixed.y - Math.SQRT1_2) < 0.001);
});

test('planner motion normalization keeps forward segments forward and stable', () => {
  const segment = normalizePlannerMotionSegment({ x: 0, y: 0 }, { x: 4, y: 0 });

  assert.equal(segment.direction, 'forward');
  assert.equal(segment.distanceMeters, 4);
  assert.equal(segment.stepCount, 1);
  assert.equal(segment.targetHeading, 0);
});

test('planner reverse segments use a short turn plus backward steps', () => {
  const segment = normalizePlannerMotionSegment({ x: 0, y: 0 }, { x: -4, y: 0 }, 0);

  assert.equal(segment.direction, 'backward');
  assert.equal(segment.shouldWalkBackward, true);
  assert.equal(segment.turnDelta, 0);
  assert.equal(segment.relativeHeading, 180);
});

test('scene positions stay inside the active grid bounds while dragging', () => {
  const clamped = clampScenePoint(42, -18, 20);

  assert.deepEqual(clamped, { x: 10, y: -10 });
  assert.deepEqual(clampScenePoint(3, 4, 20), { x: 3, y: 4 });
});

test('empty and non-motion code do not create planner waypoints', () => {
  assert.deepEqual(derivePlannerWaypointsFromCode(''), []);
  assert.deepEqual(derivePlannerWaypointsFromCode('robot.stand();'), []);
});

test('planner waypoints derived from motion code preserve coordinates', () => {
  const waypoints = derivePlannerWaypointsFromCode('robot.turnLeft(90);\nrobot.walkForward(2);');

  assert.deepEqual(waypoints[0], { id: 'planner-0', x: 0, y: 0 });
  assert.deepEqual(waypoints.at(-1), { id: 'planner-2', x: 0, y: 2 });
});

test('planner waypoints derived from moveTo commands stay absolute', () => {
  const waypoints = derivePlannerWaypointsFromCode('robot.moveTo(2.5, 1.25);\nrobot.moveTo(4.75, 3.5);');

  assert.deepEqual(waypoints.map(({ x, y }) => ({ x, y })), [
    { x: 0, y: 0 },
    { x: 2.5, y: 1.25 },
    { x: 4.75, y: 3.5 },
  ]);
});
