import React, { useState } from 'react';
import {
  getDuetArmCatalog,
  getDuetArmPoseNames,
  getDuetArmPoseTarget,
} from '../sim/duetArmCatalog.js';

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

const catalog = getDuetArmCatalog();
const candidates = [
  ...getDuetArmPoseNames().map((name) => ({
    id: `pose:${name}`,
    label: `Pose · ${name}`,
    targets: [getDuetArmPoseTarget(name)],
  })),
  ...Object.entries(catalog.gestures).map(([id, gesture]) => ({
    id: `gesture:${id}`,
    label: `Gesture · ${gesture.label}`,
    targets: gesture.poses.map((name) => getDuetArmPoseTarget(name)),
  })),
];
const candidateById = new Map(candidates.map((candidate) => [candidate.id, candidate]));
const firstCandidate = candidates[0];

export default function LegacyArmTargetTester({
  connection,
  apiFetch,
  blocked = false,
}) {
  const [candidateId, setCandidateId] = useState(firstCandidate.id);
  const [targets, setTargets] = useState(() => firstCandidate.targets.map((target) => [...target]));
  const [confirmRobotStationary, setConfirmRobotStationary] = useState(false);
  const [confirmArmAreaClear, setConfirmArmAreaClear] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [report, setReport] = useState(null);
  const [saved, setSaved] = useState(false);

  const connected = connection?.status === 'connected';
  const canTest = connected && !blocked && !busy && confirmRobotStationary && confirmArmAreaClear;
  const candidateLabel = candidateById.get(candidateId)?.label || 'Legacy arm candidate';

  const target = targets[0];

  const chooseCandidate = (nextCandidateId) => {
    const candidate = candidateById.get(nextCandidateId);
    setCandidateId(nextCandidateId);
    setTargets(candidate.targets.map((nextTarget) => [...nextTarget]));
    setReport(null);
    setSaved(false);
    setMessage('');
  };

  const updateTarget = (index, value) => {
    setTargets((current) => current.map((positions, targetIndex) => targetIndex !== 0
      ? positions
      : positions.map((position, positionIndex) => (
      positionIndex === index
        ? (value === '' ? '' : Number(value))
        : position
      ))));
    setReport(null);
    setSaved(false);
  };

  const runTest = async () => {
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
        Gesture targets run in order under one arm-SDK session. Candidates stay out of IDE and Blocks until separately reviewed and approved.
      </p>

      <label className="mt-3 block text-xs font-medium text-slate-700">
        Candidate pose or gesture
        <select
          value={candidateId}
          onChange={(event) => chooseCandidate(event.target.value)}
          disabled={busy}
          className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-2"
        >
          {candidates.map((candidate) => (
            <option key={candidate.id} value={candidate.id}>{candidate.label}</option>
          ))}
        </select>
      </label>

      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        {JOINT_NAMES.map((name, index) => (
          <label key={name} className="text-xs font-medium text-slate-700">
            {name} (rad)
            <input
              type="number"
              step="0.01"
              value={target[index]}
              onChange={(event) => updateTarget(index, event.target.value)}
              disabled={busy}
              className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2 py-1.5"
            />
          </label>
        ))}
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
          disabled={!canTest}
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
