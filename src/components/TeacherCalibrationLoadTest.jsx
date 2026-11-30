import React, { useEffect, useState } from 'react';

function formatProbe(probe) {
  if (!probe) return 'No result';
  if (probe.status === 'ok') {
    return `FSM ${probe.fsm_id}, ${probe.elapsed_ms} ms`;
  }
  const reason = probe.error || `RPC code ${probe.error_code}`;
  return `${probe.status}: ${reason}${probe.elapsed_ms == null ? '' : ` (${probe.elapsed_ms} ms)`}`;
}

function formatSensor(sensor) {
  if (!sensor) return 'No result';
  return `${sensor.successful} ok / ${sensor.failed} failed; p50 ${sensor.p50_ms ?? '—'} ms, p95 ${sensor.p95_ms ?? '—'} ms, max ${sensor.max_ms ?? '—'} ms`;
}

export default function TeacherCalibrationLoadTest({ apiFetch, onBusyChange, blocked = false }) {
  const [confirmStationary, setConfirmStationary] = useState(false);
  const [sampleHz, setSampleHz] = useState(10);
  const [isRunning, setIsRunning] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);

  useEffect(() => {
    onBusyChange(isRunning);
    return () => onBusyChange(false);
  }, [isRunning, onBusyChange]);

  const runTest = async () => {
    if (isRunning || blocked || !confirmStationary) return;
    setIsRunning(true);
    setError('');
    setResult(null);
    try {
      const report = await apiFetch('/api/robot/calibration-load-test', {
        method: 'POST',
        body: JSON.stringify({ confirm_stationary: true, sample_hz: sampleHz }),
      });
      setResult(report);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setIsRunning(false);
    }
  };

  return (
    <section className="rounded-xl border border-amber-300 bg-amber-50 p-4">
      <h3 className="text-sm font-semibold text-amber-950">Calibration sensor-load diagnostic</h3>
      <p className="mt-1 text-xs leading-5 text-amber-900">
        Runs a 10-second, no-motion test that polls pose/joint telemetry at the selected rate and LowState at 10 Hz,
        then compares read-only GetFsmId responsiveness before and during that load. It never sends
        SetVelocity, StopMove, or any other motion command. An SDK timeout can extend the report time.
      </p>
      <label className="mt-3 block text-xs font-semibold text-slate-800">
        Sensor polling rate
        <select
          aria-label="Diagnostic sensor polling rate"
          value={sampleHz}
          disabled={isRunning}
          onChange={(event) => setSampleHz(Number(event.target.value))}
          className="ml-2 rounded-md border border-amber-300 bg-white px-2 py-1"
        >
          {[10, 15, 20, 30].map((rate) => (
            <option key={rate} value={rate}>{rate} Hz</option>
          ))}
        </select>
      </label>
      <label className="mt-3 flex items-start gap-2 text-xs text-slate-800">
        <input
          type="checkbox"
          checked={confirmStationary}
          disabled={isRunning || blocked}
          onChange={(event) => setConfirmStationary(event.target.checked)}
          className="mt-0.5 h-4 w-4 accent-amber-700"
        />
        <span>I confirm the robot is physically stationary and no other controller is moving it.</span>
      </label>
      <button
        type="button"
        onClick={runTest}
        disabled={!confirmStationary || isRunning || blocked}
        className="mt-3 rounded-lg bg-amber-800 px-3 py-2 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
      >
        {isRunning ? 'Testing telemetry load…' : 'Run stationary load test'}
      </button>
      {blocked && !isRunning && (
        <p className="mt-2 text-xs text-slate-700">
          Another robot operation is active; wait until it finishes before running this diagnostic.
        </p>
      )}
      {isRunning && (
        <p role="status" className="mt-2 text-xs text-amber-900">
          Running a 10-second sensor test. The read-only SDK probe may take longer if it times out; no motion command is being sent.
        </p>
      )}
      {error && <p role="alert" className="mt-2 text-xs text-red-700">{error}</p>}
      {result && (
        <div className="mt-3 space-y-1 rounded-lg border border-amber-200 bg-white p-3 text-xs text-slate-800">
          <p className="font-semibold">
            {result.status === 'completed' ? 'Test completed' : 'Test completed with errors'}
          </p>
          <p>Motion commands sent: {result.movement_commands_sent}</p>
          <p>
            Sensor cycles: {result.sample_cycles} at {result.observed_sample_hz} Hz
            {' '}(target {result.requested_sample_hz} Hz)
          </p>
          <p>GetFsmId before load: {formatProbe(result.fsm_probe_before)}</p>
          <p>GetFsmId under load: {formatProbe(result.fsm_probe_under_load)}</p>
          <p>Pose: {formatSensor(result.sensors?.pose)}</p>
          <p>Joint state: {formatSensor(result.sensors?.joint_state)}</p>
          <p>
            LowState: {result.sensors?.low_state?.available ?? 0} available /
            {' '}{result.sensors?.low_state?.failed ?? 0} unavailable
            {result.sensors?.low_state?.latest_age_ms == null
              ? ''
              : `; latest age ${Math.round(result.sensors.low_state.latest_age_ms)} ms`}
          </p>
          {result.sensors?.pose?.last_error && <p>Pose error: {result.sensors.pose.last_error}</p>}
          {result.sensors?.joint_state?.last_error && <p>Joint-state error: {result.sensors.joint_state.last_error}</p>}
          {result.sensors?.low_state?.last_error && <p>LowState error: {result.sensors.low_state.last_error}</p>}
        </div>
      )}
    </section>
  );
}
