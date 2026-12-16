import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Plus,
  RotateCcw,
  Square,
  Trash2,
} from 'lucide-react';
import ArmUpperBodyPreview3D from './ArmUpperBodyPreview3D.jsx';
import {
  ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
  ARM_MAX_KEYFRAMES,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
  buildArmMotionFrames,
  createArmMotionWorkspace,
  defaultArmTransitionSeconds,
  getArmMotionFrameAtTime,
  getArmMotionSafetyDiagnostics,
  validateArmMotionWorkspace,
} from '../sim/g1ArmTrajectory.js';
import { G1_ARM_JOINT_LIMITS, G1_WAIST_YAW_LIMITS } from '../sim/g1ArmJointLimits.js';

const JOINT_LABELS = [
  'Left shoulder pitch', 'Left shoulder roll', 'Left shoulder yaw', 'Left elbow', 'Left wrist roll',
  'Right shoulder pitch', 'Right shoulder roll', 'Right shoulder yaw', 'Right elbow', 'Right wrist roll',
];

function retimeWorkspace(workspace, keyframes) {
  const transitions = keyframes.map((frame, index) => {
    const previous = index === 0 ? DEFAULT_ARM_POSE_RAD : keyframes[index - 1].target_rad;
    const previousWaistYaw = index === 0 ? 0 : keyframes[index - 1].waist_yaw_rad ?? 0;
    return {
      id: workspace.transitions[index]?.id || `demo-transition-${crypto.randomUUID()}`,
      from_keyframe_id: index === 0 ? null : keyframes[index - 1].id,
      to_keyframe_id: frame.id,
      duration_seconds: defaultArmTransitionSeconds(
        previous,
        frame.target_rad,
        'recorded_linear',
        previousWaistYaw,
        frame.waist_yaw_rad ?? 0,
      ),
    };
  });
  return {
    ...workspace,
    motion_type: keyframes.length === 1 ? 'pose' : 'gesture',
    keyframes,
    transitions,
    return_samples: [],
    return_transition_seconds: defaultArmTransitionSeconds(
      keyframes.at(-1).target_rad,
      DEFAULT_ARM_POSE_RAD,
      'recorded_linear',
      keyframes.at(-1).waist_yaw_rad ?? 0,
      0,
    ),
    ending: { behavior: 'release_in_final' },
  };
}

function initialWorkspace() {
  const workspace = createArmMotionWorkspace('Teacher live demo');
  return retimeWorkspace(workspace, workspace.keyframes);
}

export default function TeacherArmActionCreator({ apiFetch, connected = false, blocked = false, onClose }) {
  const [workspace, setWorkspace] = useState(initialWorkspace);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [controlsOpen, setControlsOpen] = useState(() => (
    typeof window !== 'undefined' && window.matchMedia('(min-width: 1024px)').matches
  ));
  const [playbackTime, setPlaybackTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [confirmStationary, setConfirmStationary] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [previewSafetyOverride, setPreviewSafetyOverride] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const lastTickRef = useRef(0);

  const validationError = useMemo(() => {
    try {
      validateArmMotionWorkspace(workspace);
      return '';
    } catch (error) {
      return error.message;
    }
  }, [workspace]);
  const safetyDiagnostics = useMemo(
    () => getArmMotionSafetyDiagnostics(workspace),
    [workspace],
  );
  const safetyOverrideMessages = useMemo(() => {
    const messages = [];
    const describe = (detail) => {
      const joints = detail.joint_indexes.map((index) => (
        index === 10 ? 'Waist yaw' : JOINT_LABELS[index] || G1_ARM_JOINT_NAMES[index]
      ));
      const parts = detail.parts.length === 1
        ? detail.parts[0]
        : `${detail.parts[0]} intersects ${detail.parts[1]}`;
      return `${parts}; joints: ${joints.join(', ')}.`;
    };
    safetyDiagnostics.forEach((diagnostic, index) => {
      diagnostic.poseCollisionDetails.forEach((detail, detailIndex) => {
        messages.push({
          key: `pose-${index}-${detailIndex}`,
          frame: `Pose frame ${index + 1}`,
          description: describe(detail),
        });
      });
      diagnostic.transitionCollisionDetails.forEach((detail, detailIndex) => {
        const from = index === 0 ? 'Start' : `Pose ${index}`;
        const progress = ` at ${Math.round(detail.progress * 100)}%`;
        messages.push({
          key: `transition-${index}-${detailIndex}`,
          frame: `Transition ${from} → Pose ${index + 1}${progress}`,
          description: describe(detail),
        });
      });
      diagnostic.repeatCollisionDetails.forEach((detail, detailIndex) => {
        messages.push({
          key: `repeat-${index}-${detailIndex}`,
          frame: `Repeat transition near Pose ${index + 1} at ${Math.round(detail.progress * 100)}%`,
          description: describe(detail),
        });
      });
      diagnostic.returnCollisionDetails.forEach((detail, detailIndex) => {
        const frame = detail.stage === 'final-alignment'
          ? 'Final return to rest'
          : `Recorded return ${detail.stage} ${detail.sample_index}`;
        const progress = Number.isFinite(detail.progress)
          ? ` at ${Math.round(detail.progress * 100)}%`
          : '';
        messages.push({
          key: `return-${index}-${detailIndex}`,
          frame: `${frame}${progress}`,
          description: describe(detail),
        });
      });
    });
    return messages;
  }, [safetyDiagnostics]);
  const previewFrames = useMemo(
    () => buildArmMotionFrames(workspace, { allowUnsafePreview: Boolean(validationError) }),
    [workspace, validationError],
  );
  const duration = previewFrames.at(-1)?.time || 0;
  const selectedPose = workspace.keyframes[selectedIndex];
  const animatedFrame = getArmMotionFrameAtTime(workspace, playbackTime);
  const previewPose = (playing || playbackTime > 0)
    ? animatedFrame?.joints_rad || selectedPose.target_rad
    : selectedPose.target_rad;
  const previewWaistYaw = (playing || playbackTime > 0)
    ? animatedFrame?.waist_yaw_rad ?? selectedPose.waist_yaw_rad ?? 0
    : selectedPose.waist_yaw_rad ?? 0;
  const canRun = connected && !blocked && !busy && !validationError
    && !previewSafetyOverride && confirmStationary && confirmClear;

  useEffect(() => {
    if (!playing) return undefined;
    lastTickRef.current = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const delta = Math.min(0.1, (now - lastTickRef.current) / 1000);
      lastTickRef.current = now;
      setPlaybackTime((current) => current + delta);
    }, 24);
    return () => window.clearInterval(timer);
  }, [playing, duration]);

  useEffect(() => {
    if (playing && playbackTime >= duration) {
      setPlaying(false);
      setPlaybackTime(0);
    }
  }, [playing, playbackTime, duration]);

  const changePoseJoint = (jointIndex, value) => {
    setPlaying(false);
    setPlaybackTime(0);
    const target = [...selectedPose.target_rad];
    target[jointIndex] = Number(value);
    const keyframes = workspace.keyframes.map((frame, index) => (
      index === selectedIndex ? { ...frame, target_rad: target } : frame
    ));
    const updated = retimeWorkspace(workspace, keyframes);
    try {
      validateArmMotionWorkspace(updated);
      setWorkspace(updated);
      setMessage('');
    } catch (error) {
      if (!previewSafetyOverride) {
        setMessage(`Pose change blocked: ${error.message}`);
        return;
      }
      setWorkspace(updated);
      setMessage('Safety boundary overridden for local preview and editing only; robot execution remains blocked.');
    }
  };

  const dragJoint = (jointName, delta) => {
    if (jointName === 'waist_yaw_joint') {
      changePoseWaistYaw((selectedPose.waist_yaw_rad ?? 0) + delta);
      return;
    }
    const jointIndex = G1_ARM_JOINT_NAMES.indexOf(jointName);
    if (jointIndex >= 0) {
      changePoseJoint(jointIndex, selectedPose.target_rad[jointIndex] + delta);
    }
  };

  const changePoseWaistYaw = (value) => {
    setPlaying(false);
    setPlaybackTime(0);
    const keyframes = workspace.keyframes.map((frame, index) => (
      index === selectedIndex ? { ...frame, waist_yaw_rad: Number(value) } : frame
    ));
    const updated = retimeWorkspace(workspace, keyframes);
    try {
      validateArmMotionWorkspace(updated);
      setWorkspace(updated);
      setMessage('');
    } catch (error) {
      if (!previewSafetyOverride) {
        setMessage(`Pose change blocked: ${error.message}`);
        return;
      }
      setWorkspace(updated);
      setMessage('Safety boundary overridden for local preview and editing only; robot execution remains blocked.');
    }
  };

  const addPose = () => {
    if (workspace.keyframes.length >= ARM_MAX_KEYFRAMES) return;
    const keyframes = [
      ...workspace.keyframes,
      {
        id: `demo-pose-${crypto.randomUUID()}`,
        target_rad: [...workspace.keyframes.at(-1).target_rad],
        waist_yaw_rad: workspace.keyframes.at(-1).waist_yaw_rad ?? 0,
        hold_seconds: 0.5,
      },
    ];
    const updated = retimeWorkspace(workspace, keyframes);
    setWorkspace(updated);
    setSelectedIndex(keyframes.length - 1);
    setPlaybackTime(0);
    setMessage('');
  };

  const deletePose = () => {
    if (workspace.keyframes.length <= 1 || busy) return;
    const keyframes = workspace.keyframes.filter((_, index) => index !== selectedIndex);
    setWorkspace(retimeWorkspace(workspace, keyframes));
    setSelectedIndex(Math.min(selectedIndex, keyframes.length - 1));
    setPlaybackTime(0);
    setPlaying(false);
    setMessage('');
  };

  const selectPose = (index) => {
    setSelectedIndex(index);
    setPlaying(false);
    setPlaybackTime(0);
  };

  const runOnRobot = async () => {
    if (previewSafetyOverride) {
      setMessage('Robot execution is blocked while the preview-only safety override is enabled.');
      return;
    }
    if (!canRun) return;
    setBusy(true);
    setMessage('Running transient arm sequence on the robot...');
    try {
      const result = await apiFetch('/api/robot/arm-demo-run', {
        method: 'POST',
        body: JSON.stringify({
          workspace,
          confirm_robot_stationary: confirmStationary,
          confirm_arm_area_clear: confirmClear,
        }),
      });
      setMessage(result.message || 'Arm demo completed. Control released and arms returned to rest.');
    } catch (error) {
      setMessage(error.message || 'Arm demo could not be completed.');
    } finally {
      setBusy(false);
      setConfirmStationary(false);
      setConfirmClear(false);
    }
  };

  const reset = () => {
    setWorkspace(initialWorkspace());
    setSelectedIndex(0);
    setPlaybackTime(0);
    setPlaying(false);
    setConfirmStationary(false);
    setConfirmClear(false);
    setPreviewSafetyOverride(false);
    setMessage('');
  };

  const togglePlayback = () => {
    if (playing) {
      setPlaying(false);
      return;
    }
    if (playbackTime >= duration) setPlaybackTime(0);
    setPlaying(true);
  };

  return (
    <main className="flex h-dvh min-h-0 flex-col overflow-hidden bg-[#101817] text-slate-100" data-testid="teacher-arm-demo-page">
      <header className="flex min-h-14 shrink-0 flex-wrap items-center justify-between gap-3 border-b border-white/10 bg-[#182321] px-4 py-2">
        <div className="flex items-center gap-3">
          <button type="button" onClick={onClose} aria-label="Return to teacher controls" title="Return to teacher controls" className="grid size-9 place-items-center rounded border border-white/15 text-slate-200 hover:bg-white/10">
            <ArrowLeft size={17} />
          </button>
          <div>
            <h1 className="text-sm font-semibold text-white">Live arm demo</h1>
            <p className="text-[11px] text-slate-400">
              Preview is simulated · Run on robot executes on the connected G1 · {ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND} rad/s
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={reset} disabled={busy} title="Reset poses" aria-label="Reset poses" className="grid size-9 place-items-center rounded border border-white/15 text-slate-200 hover:bg-white/10 disabled:opacity-40">
            <RotateCcw size={16} />
          </button>
          <button type="button" onClick={runOnRobot} disabled={!canRun} className="flex h-9 items-center gap-2 rounded bg-emerald-500 px-4 text-xs font-bold text-emerald-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400">
            {busy ? <Square size={14} /> : <Play size={14} />}
            {busy ? 'Running' : 'Run on robot'}
          </button>
        </div>
      </header>

      <nav aria-label="Demo poses" className="flex min-h-12 shrink-0 items-center gap-2 overflow-x-auto border-b border-white/10 px-4 py-2">
        {workspace.keyframes.map((_, index) => (
          <button
            type="button"
            key={workspace.keyframes[index].id}
            onClick={() => selectPose(index)}
            aria-pressed={selectedIndex === index}
            className={`shrink-0 rounded px-3 py-1.5 text-xs font-semibold ${selectedIndex === index ? 'bg-[#c6e86b] text-[#17211a]' : 'bg-white/5 text-slate-300 hover:bg-white/10'}`}
          >
            Pose {index + 1}
          </button>
        ))}
        <button
          type="button"
          onClick={addPose}
          disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES || busy}
          className="flex shrink-0 items-center gap-1 rounded border border-dashed border-white/25 px-3 py-1.5 text-xs font-semibold text-slate-300 hover:bg-white/10 disabled:opacity-40"
        >
          <Plus size={14} /> Add pose
        </button>
        <button
          type="button"
          onClick={deletePose}
          disabled={workspace.keyframes.length <= 1 || busy}
          aria-label={`Delete Pose ${selectedIndex + 1}`}
          className="flex shrink-0 items-center gap-1 rounded border border-rose-400/40 px-3 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-400/10 disabled:opacity-40"
        >
          <Trash2 size={14} /> Delete pose
        </button>
        <span className="ml-auto hidden shrink-0 text-[11px] text-slate-500 sm:block">
          {workspace.keyframes.length} / {ARM_MAX_KEYFRAMES}
        </span>
      </nav>

      <div className="relative flex min-h-0 flex-1">
        {controlsOpen && (
          <aside className="absolute inset-y-0 left-0 z-10 flex w-[min(88vw,330px)] flex-col border-r border-white/10 bg-[#182321] shadow-2xl lg:static lg:w-[330px] lg:shrink-0 lg:shadow-none">
            <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
              <div>
                <h2 className="text-xs font-bold uppercase text-slate-100">Pose {selectedIndex + 1} joints</h2>
                <p className="mt-0.5 text-[10px] text-slate-400">Joint angles in radians</p>
              </div>
              <button type="button" onClick={() => setControlsOpen(false)} aria-label="Hide joint controls" title="Hide joint controls" className="grid size-8 place-items-center rounded text-slate-300 hover:bg-white/10">
                <PanelLeftClose size={16} />
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
              {JOINT_LABELS.map((label, jointIndex) => {
                const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
                const value = selectedPose.target_rad[jointIndex];
                return (
                  <label key={G1_ARM_JOINT_NAMES[jointIndex]} className="block">
                    <span className="flex items-center justify-between gap-2 text-[11px] text-slate-300">
                      <span>{label}</span>
                      <output className="font-mono tabular-nums text-[#c6e86b]">{value.toFixed(2)}</output>
                    </span>
                    <input
                      type="range"
                      min={minimum}
                      max={maximum}
                      step="0.01"
                      value={value}
                      onChange={(event) => changePoseJoint(jointIndex, event.target.value)}
                      disabled={busy}
                      aria-label={label}
                      className="mt-1.5 h-2 w-full cursor-pointer accent-[#c6e86b]"
                    />
                  </label>
                );
              })}
              <label className="block border-t border-white/10 pt-3">
                <span className="flex items-center justify-between gap-2 text-[11px] text-slate-300">
                  <span>Waist yaw</span>
                  <output className="font-mono tabular-nums text-[#c6e86b]">
                    {(selectedPose.waist_yaw_rad ?? 0).toFixed(2)}
                  </output>
                </span>
                <input
                  type="range"
                  min={G1_WAIST_YAW_LIMITS[0]}
                  max={G1_WAIST_YAW_LIMITS[1]}
                  step="0.01"
                  value={selectedPose.waist_yaw_rad ?? 0}
                  onChange={(event) => changePoseWaistYaw(event.target.value)}
                  disabled={busy}
                  aria-label="Waist yaw"
                  className="mt-1.5 h-2 w-full cursor-pointer accent-[#c6e86b]"
                />
              </label>
              <p className="border-t border-white/10 pt-3 text-[10px] leading-4 text-slate-400">
                Arm and waist edits recalculate transition times at 3 rad/s. All poses and full paths are checked, including the final return.
              </p>
            </div>
          </aside>
        )}

        <section className="relative flex min-w-0 flex-1 flex-col" aria-label="Live robot simulation">
          {!controlsOpen && (
            <button type="button" onClick={() => setControlsOpen(true)} aria-label="Show joint controls" title="Show joint controls" className="absolute left-3 top-3 z-10 grid size-9 place-items-center rounded border border-white/15 bg-[#182321]/90 text-slate-100 hover:bg-white/15">
              <PanelLeftOpen size={16} />
            </button>
          )}
          <div className="relative min-h-0 flex-1 overflow-hidden bg-[radial-gradient(ellipse_at_55%_45%,rgba(159,190,154,0.18),transparent_58%),linear-gradient(145deg,#182321,#101817_58%,#1d2925)]" data-testid="teacher-arm-demo-viewport">
            <div className="pointer-events-none absolute inset-0 opacity-30" style={{ backgroundImage: 'linear-gradient(rgba(220,240,222,.07) 1px, transparent 1px), linear-gradient(90deg, rgba(220,240,222,.07) 1px, transparent 1px)', backgroundSize: '40px 40px' }} />
            <ArmUpperBodyPreview3D
              targets={previewPose}
              waistYaw={previewWaistYaw}
              onJointChange={dragJoint}
            />
            <div className="pointer-events-none absolute bottom-4 left-4 rounded border border-white/10 bg-[#101817]/75 px-3 py-2 backdrop-blur-sm">
              <p className="text-[10px] font-semibold uppercase text-[#c6e86b]">{playing ? 'Simulation running' : `Pose ${selectedIndex + 1}`}</p>
              <p className="mt-0.5 text-xs text-slate-300">Upper-body live preview</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 border-t border-white/10 bg-[#182321] px-4 py-3">
            <button type="button" onClick={togglePlayback} disabled={busy || duration <= 0} aria-label={playing ? 'Pause simulation' : 'Play simulation'} title={playing ? 'Pause simulation' : 'Play simulation'} className="grid size-9 shrink-0 place-items-center rounded bg-[#c6e86b] text-[#17211a] disabled:opacity-40">
              {playing ? <Square size={14} /> : <Play size={15} />}
            </button>
            <button type="button" onClick={() => selectPose(Math.max(0, selectedIndex - 1))} disabled={selectedIndex === 0 || busy} aria-label="Previous pose" title="Previous pose" className="grid size-8 place-items-center rounded text-slate-300 hover:bg-white/10 disabled:opacity-30">
              <ChevronLeft size={18} />
            </button>
            <button type="button" onClick={() => selectPose(Math.min(workspace.keyframes.length - 1, selectedIndex + 1))} disabled={selectedIndex >= workspace.keyframes.length - 1 || busy} aria-label="Next pose" title="Next pose" className="grid size-8 place-items-center rounded text-slate-300 hover:bg-white/10 disabled:opacity-30">
              <ChevronRight size={18} />
            </button>
            <input
              aria-label="Simulation timeline"
              type="range"
              min="0"
              max={Math.max(duration, 0.01)}
              step="0.01"
              value={Math.min(playbackTime, duration)}
              onChange={(event) => {
                setPlaying(false);
                setPlaybackTime(Number(event.target.value));
              }}
              className="min-w-24 flex-1 accent-[#c6e86b]"
            />
            <span className="min-w-20 text-right font-mono text-[10px] tabular-nums text-slate-400">
              {playbackTime.toFixed(1)} / {duration.toFixed(1)} s
            </span>
          </div>
        </section>
      </div>

      <footer className="shrink-0 border-t border-white/10 bg-[#182321] px-4 py-3">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-3">
          <div className="basis-full rounded border border-amber-300/30 bg-amber-300/5 p-2 text-[11px] leading-4 text-amber-100">
            <label className="flex items-start gap-2">
              <input
                type="checkbox"
                checked={previewSafetyOverride}
                onChange={(event) => setPreviewSafetyOverride(event.target.checked)}
                disabled={busy}
                className="mt-0.5 accent-[#c6e86b]"
              />
              <span>
                Allow edits and local preview through the modeled clearance boundary only. This never enables robot execution.
              </span>
            </label>
            {previewSafetyOverride && safetyOverrideMessages.length > 0 && (
              <div className="mt-2 border-t border-amber-300/20 pt-2" role="alert" data-testid="safety-override-details">
                <p className="font-semibold">Safety boundary overridden for preview only; robot execution remains blocked.</p>
                <p className="mt-1">Detected frames, parts, and joints:</p>
                <ul className="mt-1 grid gap-1">
                  {safetyOverrideMessages.map((entry) => (
                    <li key={entry.key}>
                      {entry.frame}: {entry.description}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
          <label className="flex items-start gap-2 text-[11px] leading-4 text-slate-300">
            <input type="checkbox" checked={confirmStationary} onChange={(event) => setConfirmStationary(event.target.checked)} disabled={busy} className="mt-0.5 accent-[#c6e86b]" />
            <span>I confirm the robot is standing still.</span>
          </label>
          <label className="flex items-start gap-2 text-[11px] leading-4 text-slate-300">
            <input type="checkbox" checked={confirmClear} onChange={(event) => setConfirmClear(event.target.checked)} disabled={busy} className="mt-0.5 accent-[#c6e86b]" />
            <span>I confirm the full arm movement area is clear.</span>
          </label>
          <div className="ml-auto min-w-56 flex-1 text-right text-[11px]" role="status" aria-live="polite">
            {validationError ? <span className="text-rose-300">Safety check blocked: {validationError}</span> : null}
            {previewSafetyOverride && validationError
              ? <span className="ml-2 text-amber-200">Robot execution remains disabled.</span>
              : null}
            {!validationError && previewSafetyOverride
              ? <span className="text-amber-200">Disable the preview-only override to allow robot execution.</span>
              : null}
            {!validationError && message ? <span className="text-slate-300">{message}</span> : null}
            {!validationError && !message && !connected ? <span className="text-amber-300">Connect the Legacy SDK before running.</span> : null}
            {!validationError && !message && connected && blocked ? <span className="text-amber-300">Another robot operation is active.</span> : null}
            {!validationError && !previewSafetyOverride && !message && connected && !blocked && !canRun ? <span className="text-slate-400">Confirm both safety checks to enable robot run.</span> : null}
          </div>
        </div>
      </footer>
    </main>
  );
}
