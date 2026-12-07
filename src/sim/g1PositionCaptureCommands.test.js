import assert from 'node:assert/strict';
import test from 'node:test';
import {
  validateLegacyPositionCapture,
} from './g1PositionCaptureCommands.js';

test('legacy position capture accepts a bounded sequence of locomotion and arm commands', () => {
  const capture = validateLegacyPositionCapture(
    '  Turn and move  ',
    'robot.walktime(1)\nrobot.turn("left", 90)\nrobot.arm_action("release arm")',
  );

  assert.equal(capture.name, 'Turn and move');
  assert.equal(
    capture.code,
    'robot.walktime(1)\nrobot.turn("left", 90)\nrobot.arm_action("release arm")',
  );
});

test('legacy position capture bounds fast walking and rejects unsafe program structures', () => {
  const boundedFast = validateLegacyPositionCapture('Fast', 'robot.fastwalk(21)');
  assert.equal(boundedFast.code, 'robot.fastwalk(20)');
  assert.throws(
    () => validateLegacyPositionCapture(
      'Conditional',
      'if robot.front_distance_m() < 1:\n    robot.walktime(1)',
    ),
    /not conditions or concurrent blocks/,
  );
  assert.throws(
    () => validateLegacyPositionCapture(
      'Long sequence',
      Array(11).fill('robot.turn("left", 180)').join('\n'),
    ),
    /five-minute capture limit/,
  );
});

test('rate-sweep movement cycles are bounded Legacy forward and backward commands', () => {
  const legacy = validateLegacyPositionCapture(
    'G1 sensor-rate sweep',
    'robot.walktime(1)\nrobot.backwardtime(1)',
  );

  assert.equal(legacy.usesLocomotion, true);
});

test('legacy position capture accepts and estimates fast walking in both modes', () => {
  const capture = validateLegacyPositionCapture(
    'Fast walk calibration',
    'robot.fastwalk(5)\nrobot.fastwalktime(5)',
  );

  assert.equal(capture.usesLocomotion, true);
});
