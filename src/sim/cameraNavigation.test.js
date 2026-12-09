import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_CAMERA_DISTANCE, DEFAULT_CAMERA_PITCH, DEFAULT_CAMERA_TARGET_HEIGHT,
  DEFAULT_CAMERA_YAW, getCameraPanDirection, getCameraPanTargetOffset, getCameraTargetFromBounds,
} from './cameraNavigation.js';

test('default camera view faces the G1 robot and frames it prominently', () => {
  assert.equal(DEFAULT_CAMERA_YAW, 0);
  assert.equal(DEFAULT_CAMERA_PITCH, 0.68);
  assert.equal(DEFAULT_CAMERA_DISTANCE, 9.5);
  assert.equal(DEFAULT_CAMERA_TARGET_HEIGHT, 0.8);
});

test('camera target centers visible robot bounds at its origin', () => {
  assert.deepEqual(
    getCameraTargetFromBounds(
      { min: { x: 1, y: 0, z: -2 }, max: { x: 3, y: 2, z: 4 } },
      { x: 4, y: 0, z: 5 },
    ),
    { x: -2, y: 1, z: -4 },
  );
});

test('keyboard directions match the camera keypad directions', () => {
  assert.deepEqual(getCameraPanDirection('ArrowUp'), [0, 1]);
  assert.deepEqual(getCameraPanDirection('w'), [0, 1]);
  assert.deepEqual(getCameraPanDirection('ArrowDown'), [0, -1]);
  assert.deepEqual(getCameraPanDirection('s'), [0, -1]);
  assert.deepEqual(getCameraPanDirection('ArrowLeft'), [-1, 0]);
  assert.deepEqual(getCameraPanDirection('ArrowRight'), [1, 0]);
  assert.equal(getCameraPanDirection('q'), null);
});

test('view up and down move the camera target in the intuitive screen direction', () => {
  assert.deepEqual(getCameraPanTargetOffset(0, 1, 1), { horizontal: 0, forward: -1 });
  assert.deepEqual(getCameraPanTargetOffset(0, -1, 1), { horizontal: 0, forward: 1 });
  assert.deepEqual(getCameraPanTargetOffset(1, 0, 1), { horizontal: 1, forward: -0 });
});
