import test from 'node:test';
import assert from 'node:assert/strict';
import { getDuetArmCatalog, getDuetArmPoseNames, getDuetArmPoseTarget } from './duetArmCatalog.js';
import { DUET_COMMANDS } from './duetCommands.js';
import { G1_ARM_JOINT_LIMITS } from './g1ArmJointLimits.js';
import { getLegacyArmMotionCandidates, getLegacyArmMotionCandidate } from './legacyArmLibrary.js';

test('Legacy tester exposes every DUET pose, gesture, sequence, and pose macro', () => {
  const candidates = getLegacyArmMotionCandidates();
  const ids = new Set(candidates.map(({ catalog_id }) => catalog_id));
  const catalog = getDuetArmCatalog();

  candidates.forEach((candidate) => {
    assert.equal(typeof candidate.catalog_id, 'string');
    assert.ok(candidate.catalog_id.length > 0);
  });

  getDuetArmPoseNames().forEach((name) => {
    assert.ok(ids.has(`duet:pose:${name}`));
    assert.deepEqual(getLegacyArmMotionCandidate(`duet:pose:${name}`).targets[0], getDuetArmPoseTarget(name));
    assert.ok(ids.has(`duet:macro:hold_pose:${name}`));
    assert.ok(ids.has(`duet:macro:hold_pose_until_reset:${name}`));
  });
  Object.keys(catalog.gestures).forEach((name) => {
    assert.ok(ids.has(`duet:gesture:${name}`));
  });
  DUET_COMMANDS.filter(({ armPoses }) => armPoses?.length).forEach(({ method }) => {
    assert.ok(ids.has(`duet:sequence:${method}`));
  });
  assert.equal(ids.size, candidates.length);
});

test('Legacy library targets stay inside the actual G1 arm limits', () => {
  getLegacyArmMotionCandidates().forEach(({ catalog_id, targets }) => {
    assert.ok(targets.length > 0 && targets.length <= 32, catalog_id);
    targets.forEach((target) => {
      assert.equal(target.length, G1_ARM_JOINT_LIMITS.length, catalog_id);
      target.forEach((value, index) => {
        const [minimum, maximum] = G1_ARM_JOINT_LIMITS[index];
        assert.ok(value >= minimum && value <= maximum, `${catalog_id} joint ${index}`);
      });
    });
  });
});
