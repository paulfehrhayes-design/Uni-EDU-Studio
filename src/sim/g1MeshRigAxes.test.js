import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import test from 'node:test';
import * as THREE from 'three';
import {
  clampMujocoJointAngle, composeMujocoJointQuaternion, convertMujocoAxisToView,
  getMujocoJointAngle, G1_ARM_PREVIEW_MESH_PATH, G1_ARM_PREVIEW_MODEL_PATH,
  G1_MESH_ARM_JOINT_NAMES,
} from './g1MeshRigAxes.js';
test('arm preview uses the matching 23-DoF torso and wrist meshes', () => {
  const modelPath = new URL(`../../public${G1_ARM_PREVIEW_MODEL_PATH}`, import.meta.url);
  const model = readFileSync(modelPath, 'utf8');

  assert.match(model, /<mujoco model="g1_23dof_rev_1_0">/);
  assert.match(model, /mesh="torso_link_23dof_rev_1_0"/);
  assert.match(model, /name="left_wrist_roll_rubber_hand"/);
  assert.doesNotMatch(model, /name="left_wrist_pitch_joint"/);
  for (const mesh of [
    'head_link.STL',
    'logo_link.STL',
    'torso_link_23dof_rev_1_0.STL',
    'left_shoulder_pitch_link.STL',
    'left_shoulder_roll_link.STL',
    'left_shoulder_yaw_link.STL',
    'left_elbow_link.STL',
    'left_wrist_roll_rubber_hand.STL',
    'right_shoulder_pitch_link.STL',
    'right_shoulder_roll_link.STL',
    'right_shoulder_yaw_link.STL',
    'right_elbow_link.STL',
    'right_wrist_roll_rubber_hand.STL',
  ]) {
    assert.ok(
      existsSync(new URL(`../../public${G1_ARM_PREVIEW_MESH_PATH}/${mesh}`, import.meta.url)),
      `${mesh} is present for the 23-DoF arm preview`,
    );
  }
});

test('G1 wrist-roll MuJoCo axis maps to the mesh rig longitudinal view axis', () => {
  const rig = readFileSync(new URL('../../public/g1/g1.xml', import.meta.url), 'utf8');
  assert.match(rig, /<default class="wrist_roll">\s*<joint axis="1 0 0"/);
  assert.match(rig, /<joint name="left_wrist_roll_joint" class="wrist_roll"/);

  assert.deepEqual(convertMujocoAxisToView('0 1 0'), { axis: 'x', sign: 1 });
  assert.deepEqual(convertMujocoAxisToView('0 0 1'), { axis: 'y', sign: 1 });
  assert.deepEqual(convertMujocoAxisToView('1 0 0'), { axis: 'z', sign: 1 });
  assert.deepEqual(convertMujocoAxisToView('-1 0 0'), { axis: 'z', sign: -1 });
  assert.equal(convertMujocoAxisToView('0 0 0'), null);
});

test('simulated G1 arm joints stay within ranges inherited from their MuJoCo joint classes', () => {
  const rig = readFileSync(new URL('../../public/g1/g1.xml', import.meta.url), 'utf8');
  assert.match(rig, /<default class="elbow">\s*<joint[^>]*range="-1\.0472 2\.0944"/);
  assert.match(rig, /<joint name="left_elbow_joint" class="elbow"/);
  assert.match(rig, /<joint name="right_elbow_joint" class="elbow"/);

  const elbowRange = '-1.0472 2.0944';
  const lowerElbowLimit = -1.0472 * (180 / Math.PI);
  const upperElbowLimit = 2.0944 * (180 / Math.PI);
  assert.ok(Math.abs(clampMujocoJointAngle(-75, elbowRange) - lowerElbowLimit) < 1e-9);
  assert.ok(Math.abs(clampMujocoJointAngle(-90, elbowRange) - lowerElbowLimit) < 1e-9);
  assert.ok(Math.abs(clampMujocoJointAngle(130, elbowRange) - upperElbowLimit) < 1e-9);
  assert.equal(clampMujocoJointAngle(-45, elbowRange), -45);
});

test('mesh joint rotation preserves the model body transform before applying the joint angle', () => {
  const bodyRotation = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), Math.PI / 6);
  const elbowAxis = convertMujocoAxisToView('0 1 0');
  const composed = composeMujocoJointQuaternion(bodyRotation, elbowAxis, Math.PI / 4);
  const expected = bodyRotation.clone().multiply(
    new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI / 4),
  );

  assert.ok(composed.angleTo(expected) < 1e-10);
  assert.ok(composeMujocoJointQuaternion(bodyRotation, elbowAxis, 0).angleTo(bodyRotation) < 1e-10);
});

test('mesh knee joints resolve legacy state names', () => {
  assert.equal(getMujocoJointAngle({ left_knee_pitch: 32 }, 'left_knee_joint'), 32);
  assert.equal(getMujocoJointAngle({
    right_knee_joint: 0,
    right_knee_pitch_joint: 47,
  }, 'right_knee_joint'), 47);
  assert.equal(getMujocoJointAngle({ right_knee_joint: 12 }, 'right_knee_joint'), 12);
});
