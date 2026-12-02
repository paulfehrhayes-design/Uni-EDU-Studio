import { useState } from 'react';
import {
  getLegacyArmMotionCandidates,
} from '../sim/legacyArmLibrary.js';
import {
  clampG1ArmJointPosition,
  G1_ARM_JOINT_LIMITS,
  roundG1ArmJointPosition,
} from '../sim/g1ArmJointLimits.js';
import { createArmMotionWorkspace } from '../sim/g1ArmTrajectory.js';
import {
  isG1ArmTargetCollisionFree,
  mirrorG1ArmTarget,
} from '../sim/g1ArmKinematics.js';

const JOINT_NAMES = [
  'Left shoulder pitch',
  'Left shoulder roll',
  'Left shoulder yaw',
  'Left elbow',
  'Left wrist roll',
  'Right shoulder pitch',
  'Right shoulder roll',
  'Right shoulder yaw',
  'Right elbow',
  'Right wrist roll',
];

const candidates = getLegacyArmMotionCandidates();
const candidateById = new Map(candidates.map((candidate) => [candidate.catalog_id, candidate]));
const firstCandidate = candidates[0];
const MAX_TARGETS = 32;

export default function LegacyArmTargetTester({
  apiFetch,
  connected = false,
  blocked = false,
  onOpenPlanner,
}) {
  const [candidateId, setCandidateId] = useState(firstCandidate.catalog_id);
  const [targets, setTargets] = useState(() => firstCandidate.targets.map((target) => [...target]));
  const [confirmRobotStationary, setConfirmRobotStationary] = useState(false);
  const [confirmArmAreaClear, setConfirmArmAreaClear] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [report, setReport] = useState(null);
  const [saved, setSaved] = useState(false);

  const canTest = connected && !blocked && !busy && confirmRobotStationary && confirmArmAreaClear;
  const targetsAreValid = targets.every((target) => (
    target.length === JOINT_NAMES.length && target.every((position, jointIndex) => {
      const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
      return Number.isFinite(position) && position >= minimum && position <= maximum;
    })
  ));
  const candidateLabel = candidateById.get(candidateId)?.label || 'Custom arm sequence';

  const chooseCandidate = (nextCandidateId) => {
    const candidate = candidateById.get(nextCandidateId);
    setCandidateId(nextCandidateId);
    if (candidate) {
      setTargets(candidate.targets.map((nextTarget) => [...nextTarget]));
    }
    setReport(null);
    setSaved(false);
    setMessage('');
  };

  const updateTarget = (targetIndex, jointIndex, value) => {
    setTargets((current) => {
      const next = current.map((positions, index) => (
      index !== targetIndex
        ? positions
        : positions.map((position, positionIndex) => (
          positionIndex === jointIndex
          ? (value === '' ? '' : roundG1ArmJointPosition(jointIndex, Number(value)))
            : position
        ))
      ));
      if (isG1ArmTargetCollisionFree(next[targetIndex].map((position) => (
        typeof position === 'number' ? position : 0
      )))) {
        setMessage('');
        return next;
      }
      setMessage('That pose would move an arm through the robot. The joint was not changed.');
      return current;
    });
    setCandidateId('custom:sequence');
    setReport(null);
    setSaved(false);
  };

  const mirrorArm = (targetIndex, sourceSide) => {
    const target = mirrorG1ArmTarget(targets[targetIndex], sourceSide);
    if (!isG1ArmTargetCollisionFree(target)) {
      setMessage('That mirrored pose would move an arm through the robot. The waypoint was not changed.');
      return;
    }
    setTargets((current) => current.map((positions, index) => (
      index === targetIndex ? target : positions
    )));
    setCandidateId('custom:sequence');
    setReport(null);
    setSaved(false);
    setMessage(`Mirrored ${sourceSide} arm to ${sourceSide === 'left' ? 'right' : 'left'} arm in waypoint ${targetIndex + 1}.`);
  };

  const addWaypoint = () => {
    setTargets((current) => (
      current.length >= MAX_TARGETS
        ? current
        : [...current, [...current[current.length - 1]]]
    ));
    setCandidateId('custom:sequence');
    setReport(null);
    setSaved(false);
    setMessage('');
  };

  const removeWaypoint = (targetIndex) => {
    setTargets((current) => (
      current.length <= 1
        ? current
        : current.filter((_, index) => index !== targetIndex)
    ));
    setCandidateId('custom:sequence');
    setReport(null);
    setSaved(false);
    setMessage('');
  };

  const openCandidateInPlanner = () => {
    const candidate = candidateById.get(candidateId);
    const workspace = createArmMotionWorkspace(
      candidate?.label || 'Custom Legacy arm sequence',
      {
        targets,
        holdSecondsByTarget: candidate?.hold_seconds_by_target,
        catalogSource: candidate
          ? { id: candidate.catalog_id, label: candidate.label }
          : null,
      },
    );
    onOpenPlanner(workspace);
  };

  const runTest = async () => {
    if (!targetsAreValid) {
      setMessage('Enter a finite angle for every joint in every waypoint before testing.');
      return;
    }
    setBusy(true);
    setMessage('');
    setReport(null);
    setSaved(false);
    try {
      const result = await apiFetch('/api/robot/arm-target-test', {
        method: 'POST',
        body: JSON.stringify({
          targets_rad: targets,
          candidate_id: candidateId,
          catalog_id: candidateById.get(candidateId)?.catalog_id || null,
          hold_seconds: 1.5,
          confirm_robot_stationary: confirmRobotStationary,
          confirm_arm_area_clear: confirmArmAreaClear,
        }),
      });
      setReport(result);
      setMessage(
        result.passed_threshold
          ? 'Measured P95 error meets the 0.10 rad threshold. Teacher review is still required.'
          : 'Measured P95 error exceeds the 0.10 rad threshold. This target is not approved.',
      );
    } catch (error) {
      setMessage(error.message || 'Legacy arm target test failed.');
    } finally {
      setBusy(false);
    }
  };

  const saveRecording = async () => {
    if (!report?.recording) return;
    setBusy(true);
    setMessage('');
    try {
      await apiFetch('/api/robot/recordings', {
        method: 'POST',
        body: JSON.stringify(report.recording),
      });
      setSaved(true);
      setMessage('Measured arm test recording saved. It remains a candidate and is not approved for student execution.');
    } catch (error) {
      setMessage(error.message || 'Could not save the measured arm test recording.');
    } finally {
      setBusy(false);
    }
  };

  const downloadReport = () => {
    if (!report) return;
    const blob = new Blob([JSON.stringify({
      report: {
        candidate_id: report.candidate_id,
        channel: report.channel,
        target_rad: report.target_rad,
        targets_rad: report.targets_rad,
        movement_duration_seconds: report.movement_duration_seconds,
        sample_count: report.sample_count,
        target_results: report.target_results,
        p95_error_rad_by_joint: report.p95_error_rad_by_joint,
        threshold_rad: report.threshold_rad,
        passed_threshold: report.passed_threshold,
        teacher_review_required: report.teacher_review_required,
      },
      recording: report.recording,
    }, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `legacy-arm-test-${candidateId.replace(':', '-')}.json`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="rounded-xl border border-amber-300 bg-amber-50 p-4">
      <h3 className="text-sm font-semibold uppercase tracking-wide text-amber-950">
        Legacy Arm SDK target tester
      </h3>
      <p className="mt-1 text-xs text-amber-900">
        Teacher-only physical test using <code>rt/arm_sdk</code> (not DUET or <code>rt/lowcmd</code>).
        The catalog includes {candidates.length} pose, gesture, sequence, and pose-macro candidates, plus custom motions.
        A complete motion runs in order under one arm-SDK session. Candidates stay out of IDE and Blocks until tested, physically reviewed, and approved.
      </p>
      <button
        type="button"
        onClick={openCandidateInPlanner}
        disabled={busy}
        className="mt-3 rounded-md bg-cyan-800 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
      >
        Open selected candidate in visual planner
      </button>

      <label className="mt-3 block text-xs font-medium text-slate-700">
        Candidate pose or gesture
        <select
          value={candidateId}
          onChange={(event) => chooseCandidate(event.target.value)}
          disabled={busy}
          className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-2"
        >
          <option value="custom:sequence">Custom arm sequence</option>
          {[
            ['DUET poses', candidates.filter(({ catalog_id: id }) => id.startsWith('duet:pose:'))],
            ['DUET gestures', candidates.filter(({ catalog_id: id }) => id.startsWith('duet:gesture:'))],
            ['Authored sequences and macros', candidates.filter(({ catalog_id: id }) => (
              id.startsWith('duet:sequence:') || id.startsWith('duet:macro:')
            ))],
          ].map(([label, entries]) => (
            <optgroup key={label} label={`${label} (${entries.length})`}>
              {entries.map((candidate) => (
                <option key={candidate.catalog_id} value={candidate.catalog_id}>{candidate.label}</option>
              ))}
            </optgroup>
          ))}
        </select>
      </label>

      <div className="mt-3 space-y-3">
        {targets.map((target, targetIndex) => (
          <div
            key={targetIndex}
            role="group"
            aria-labelledby={`legacy-arm-waypoint-${targetIndex}`}
            className="rounded-lg border border-amber-200 bg-white/70 p-3"
          >
            <div className="flex items-center justify-between gap-2">
              <h4 id={`legacy-arm-waypoint-${targetIndex}`} className="text-xs font-semibold text-slate-800">
                Waypoint {targetIndex + 1}
              </h4>
              <div className="flex flex-wrap justify-end gap-1">
                <button
                  type="button"
                  onClick={() => mirrorArm(targetIndex, 'left')}
                  disabled={busy}
                  aria-label={`Mirror left arm to right in waypoint ${targetIndex + 1}`}
                  className="rounded border border-cyan-700 px-2 py-1 text-[11px] font-medium text-cyan-900 disabled:opacity-50"
                >
                  Left → right
                </button>
                <button
                  type="button"
                  onClick={() => mirrorArm(targetIndex, 'right')}
                  disabled={busy}
                  aria-label={`Mirror right arm to left in waypoint ${targetIndex + 1}`}
                  className="rounded border border-cyan-700 px-2 py-1 text-[11px] font-medium text-cyan-900 disabled:opacity-50"
                >
                  Right → left
                </button>
                <button
                  type="button"
                  onClick={() => removeWaypoint(targetIndex)}
                  disabled={busy || targets.length <= 1}
                  aria-label={`Remove waypoint ${targetIndex + 1}`}
                  className="rounded border border-slate-300 px-2 py-1 text-[11px] font-medium text-slate-700 disabled:opacity-50"
                >
                  Remove
                </button>
              </div>
            </div>
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              {JOINT_NAMES.map((name, jointIndex) => (
                <label key={name} className="text-xs font-medium text-slate-700">
                  {name} (rad; {G1_ARM_JOINT_LIMITS[jointIndex][0]} to {G1_ARM_JOINT_LIMITS[jointIndex][1]})
                  <input
                    type="number"
                    step="0.01"
                    min={G1_ARM_JOINT_LIMITS[jointIndex][0]}
                    max={G1_ARM_JOINT_LIMITS[jointIndex][1]}
                    value={Number.isFinite(target[jointIndex]) ? target[jointIndex].toFixed(2) : target[jointIndex]}
                    onChange={(event) => updateTarget(targetIndex, jointIndex, event.target.value)}
                    onBlur={(event) => {
                      const value = event.currentTarget.valueAsNumber;
                      if (Number.isFinite(value)) {
                        updateTarget(
                          targetIndex,
                          jointIndex,
                          String(clampG1ArmJointPosition(jointIndex, value)),
                        );
                      }
                    }}
                    disabled={busy}
                    aria-label={`${name}, waypoint ${targetIndex + 1} (rad)`}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5"
                  />
                </label>
              ))}
            </div>
          </div>
        ))}
        <button
          type="button"
          onClick={addWaypoint}
          disabled={busy || targets.length >= MAX_TARGETS}
          className="rounded-md border border-amber-700 px-3 py-2 text-xs font-semibold text-amber-950 disabled:opacity-50"
        >
          Add waypoint ({targets.length}/{MAX_TARGETS})
        </button>
      </div>

      <div className="mt-3 grid gap-2 text-xs text-amber-950">
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={confirmRobotStationary}
            onChange={(event) => setConfirmRobotStationary(event.target.checked)}
            disabled={busy}
          />
          I have confirmed the robot is upright and standing still.
        </label>
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            checked={confirmArmAreaClear}
            onChange={(event) => setConfirmArmAreaClear(event.target.checked)}
            disabled={busy}
          />
          I have cleared the arm movement area and am supervising the test.
        </label>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={runTest}
          disabled={!canTest || !targetsAreValid}
          className="rounded-md bg-amber-800 px-3 py-2 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy ? 'Testing…' : 'Test target on Legacy G1'}
        </button>
        {report && (
          <>
            <button
              type="button"
              onClick={saveRecording}
              disabled={busy || saved}
              className="rounded-md border border-amber-700 px-3 py-2 text-xs font-semibold text-amber-950 disabled:opacity-50"
            >
              {saved ? 'Recording saved' : 'Save measured recording'}
            </button>
            <button
              type="button"
              onClick={downloadReport}
              disabled={busy}
              className="rounded-md border border-amber-700 px-3 py-2 text-xs font-semibold text-amber-950 disabled:opacity-50"
            >
              Download test JSON
            </button>
          </>
        )}
      </div>

      {!connected && (
        <p className="mt-2 text-xs text-slate-700">Connect the Legacy G1 SDK before running a physical target test.</p>
      )}
      {connected && !blocked && !busy && (!confirmRobotStationary || !confirmArmAreaClear) && (
        <p className="mt-2 text-xs text-slate-700">
          Confirm both that the robot is upright and still and that the arm movement area is clear to enable testing.
        </p>
      )}
      {!targetsAreValid && (
        <p className="mt-2 text-xs text-amber-900">Enter a finite angle for every joint in every waypoint before testing.</p>
      )}
      {blocked && (
        <p className="mt-2 text-xs text-slate-700">Another robot operation is active; testing is disabled.</p>
      )}
      {message && (
        <p role="status" className="mt-2 text-xs text-amber-950">{message}</p>
      )}
      {report && (
        <div className="mt-3 rounded-lg border border-amber-200 bg-white p-3">
          <p className="text-xs font-medium text-slate-800">Measured candidate: {candidateLabel}</p>
          <p className="text-xs font-semibold text-slate-900">
            {report.passed_threshold ? 'Threshold passed; teacher approval still required' : 'Threshold not passed'}
          </p>
          <p className="mt-1 text-xs text-slate-700">
            P95 settled-pose threshold: {report.threshold_rad.toFixed(2)} rad · targets: {report.targets_rad.length} · samples: {report.sample_count}
          </p>
          {report.target_results.map((targetResult) => (
            <div key={targetResult.target_index} className="mt-2 border-t border-slate-100 pt-2">
              <p className="text-xs font-medium text-slate-800">
                Target {targetResult.target_index + 1}: {targetResult.passed_threshold ? 'pass' : 'fail'} · {targetResult.sample_count} samples
              </p>
              <ul className="mt-1 grid gap-1 sm:grid-cols-2">
                {Object.entries(targetResult.p95_error_rad_by_joint).map(([name, error]) => (
                  <li key={name} className="text-[11px] text-slate-700">
                    {name.replaceAll('_', ' ')}: {error.toFixed(3)} rad
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
