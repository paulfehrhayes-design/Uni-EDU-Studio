import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown, ArrowUp, Check, Copy, Download, Pause, Play, Plus, Save, Trash2, Upload, X,
} from 'lucide-react';
import ArmUpperBodyPreview3D from './ArmUpperBodyPreview3D.jsx';
import {
  ARM_MAX_KEYFRAMES,
  ARM_PREVIEW_SAMPLE_RATES_HZ,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
  buildArmMotionFrames,
  createArmMotionWorkspace,
  createRobotTrajectoryTargets,
  minimumArmTransitionSeconds,
  normalizeArmMotionWorkspace,
  promoteArmMotionFrame,
} from '../sim/g1ArmTrajectory.js';
import { clampG1ArmJointPosition, G1_ARM_JOINT_LIMITS } from '../sim/g1ArmJointLimits.js';

const JOINT_LABELS = [
  'Left shoulder pitch', 'Left shoulder roll', 'Left shoulder yaw', 'Left elbow', 'Left wrist roll',
  'Right shoulder pitch', 'Right shoulder roll', 'Right shoulder yaw', 'Right elbow', 'Right wrist roll',
];

function resetLifecycle() {
  return { test_status: 'untested', test_evidence: null, approved: false, published_command: null };
}

function updateWorkspace(setWorkspace, updater) {
  setWorkspace((current) => {
    const updated = updater(current);
    const sameTrajectory = JSON.stringify([current.keyframes, current.ending])
      === JSON.stringify([updated.keyframes, updated.ending]);
    return {
      ...updated,
      lifecycle: sameTrajectory ? current.lifecycle : resetLifecycle(),
      editor: { ...updated.editor, is_playing: false },
    };
  });
}

function ensureSafeTiming(keyframes, ending) {
  let previous = DEFAULT_ARM_POSE_RAD;
  const adjusted = keyframes.map((frame) => {
    const transition = Math.max(
      frame.transition_seconds,
      minimumArmTransitionSeconds(previous, frame.target_rad),
    );
    previous = frame.target_rad;
    return { ...frame, transition_seconds: transition };
  });
  return { keyframes: adjusted, ending };
}

function saveJsonFile(filename, payload) {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export default function ArmMotionPlanner({
  apiFetch,
  open,
  onClose,
  connected,
  blocked,
  initialWorkspace = null,
  onMotionPublished,
  fullPage = false,
}) {
  const [workspace, setWorkspace] = useState(() => createArmMotionWorkspace());
  const [savedWorkspaces, setSavedWorkspaces] = useState([]);
  const [selectedId, setSelectedId] = useState(workspace.keyframes[0].id);
  const [playbackTime, setPlaybackTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [confirmStationary, setConfirmStationary] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [confirmObserved, setConfirmObserved] = useState(false);
  const [observationNotes, setObservationNotes] = useState('');
  const fileInputRef = useRef(null);
  const lastTickRef = useRef(0);
  const initialWorkspaceRef = useRef(initialWorkspace);
  const workspaceIdRef = useRef(workspace.id);
  initialWorkspaceRef.current = initialWorkspace;
  workspaceIdRef.current = workspace.id;
  const selectedIndex = workspace.keyframes.findIndex((frame) => frame.id === selectedId);
  const safeSelectedIndex = Math.max(0, selectedIndex);
  const selectedFrame = workspace.keyframes[safeSelectedIndex];
  const previewFrames = useMemo(() => buildArmMotionFrames(workspace), [workspace]);
  const robotTrajectory = useMemo(() => createRobotTrajectoryTargets(workspace), [workspace]);
  const duration = previewFrames.at(-1)?.time || 0;
  const currentPreviewFrame = previewFrames.reduce((nearest, frame) => (
    Math.abs(frame.time - playbackTime) < Math.abs(nearest.time - playbackTime) ? frame : nearest
  ), previewFrames[0]);
  const canTest = connected && !blocked && !busy && confirmStationary && confirmClear;

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    apiFetch('/api/robot/arm-workspaces')
      .then(({ workspaces }) => {
        if (!active) return;
        const normalizedWorkspaces = (workspaces || []).map(normalizeArmMotionWorkspace);
        setSavedWorkspaces(normalizedWorkspaces);
        const existing = initialWorkspaceRef.current
          || workspaces?.find((item) => item.id === workspaceIdRef.current)
          || normalizedWorkspaces[0];
        if (!existing) return;
        const normalizedExisting = normalizeArmMotionWorkspace(existing);
        setWorkspace(normalizedExisting);
        setSelectedId(normalizedExisting.editor?.selected_keyframe_id || normalizedExisting.keyframes[0].id);
        setPlaybackTime(Number.isFinite(normalizedExisting.editor?.playback_time_seconds)
          ? normalizedExisting.editor.playback_time_seconds
          : 0);
        setConfirmStationary(false);
        setConfirmClear(false);
        setConfirmObserved(false);
        setObservationNotes('');
      })
      .catch((error) => {
        if (active) setMessage(error.message || 'Could not load saved arm workspaces.');
      });
    return () => { active = false; };
  }, [open, apiFetch, initialWorkspace?.id]);

  useEffect(() => {
    if (!playing) return undefined;
    lastTickRef.current = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const delta = Math.min(0.1, (now - lastTickRef.current) / 1000);
      lastTickRef.current = now;
      setPlaybackTime((current) => {
        const next = current + delta;
        if (next >= duration) {
          setPlaying(false);
          return duration;
        }
        return next;
      });
    }, 30);
    return () => window.clearInterval(timer);
  }, [playing, duration]);

  if (!open) return null;

  const changePoseJoint = (jointIndex, value) => {
    if (!Number.isFinite(value)) return;
    const target = selectedFrame.target_rad.map((position, index) => (
      index === jointIndex ? clampG1ArmJointPosition(index, value) : position
    ));
    updateWorkspace(setWorkspace, (current) => {
      const frames = current.keyframes.map((frame, index) => (
        index === safeSelectedIndex ? { ...frame, target_rad: target } : frame
      ));
      const safe = ensureSafeTiming(frames, current.ending);
      return { ...current, ...safe };
    });
  };

  const updateFrame = (key, value) => {
    if (!Number.isFinite(value) || value < 0 || value > 3600) return;
    updateWorkspace(setWorkspace, (current) => ({
      ...current,
      keyframes: current.keyframes.map((frame, index) => (
        index === safeSelectedIndex
          ? {
            ...frame,
            [key]: key === 'transition_seconds'
              ? Math.max(value, minimumArmTransitionSeconds(
                safeSelectedIndex > 0
                  ? current.keyframes[safeSelectedIndex - 1].target_rad
                  : DEFAULT_ARM_POSE_RAD,
                frame.target_rad,
              ))
              : value,
          }
          : frame
      )),
    }));
  };

  const addFrame = (duplicate = false) => {
    if (workspace.keyframes.length >= ARM_MAX_KEYFRAMES) return;
    const source = selectedFrame;
    const newFrame = {
      id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
      target_rad: duplicate ? [...source.target_rad] : [...DEFAULT_ARM_POSE_RAD],
      transition_seconds: duplicate ? 1 : 0,
      hold_seconds: 1,
    };
    const frames = [...workspace.keyframes];
    const nextIndex = safeSelectedIndex + 1;
    frames.splice(nextIndex, 0, newFrame);
    const previous = nextIndex > 0 ? frames[nextIndex - 1].target_rad : DEFAULT_ARM_POSE_RAD;
    newFrame.transition_seconds = Math.max(
      newFrame.transition_seconds,
      minimumArmTransitionSeconds(previous, newFrame.target_rad),
    );
    updateWorkspace(setWorkspace, (current) => ({
      ...current,
      ...ensureSafeTiming(frames, current.ending),
    }));
    setSelectedId(newFrame.id);
  };

  const moveFrame = (offset) => {
    const nextIndex = safeSelectedIndex + offset;
    if (nextIndex < 0 || nextIndex >= workspace.keyframes.length) return;
    updateWorkspace(setWorkspace, (current) => {
      const frames = [...current.keyframes];
      [frames[safeSelectedIndex], frames[nextIndex]] = [frames[nextIndex], frames[safeSelectedIndex]];
      return { ...current, ...ensureSafeTiming(frames, current.ending) };
    });
  };

  const removeFrame = () => {
    if (workspace.keyframes.length <= 1) return;
    const frames = workspace.keyframes.filter((frame) => frame.id !== selectedId);
    const next = frames[Math.min(safeSelectedIndex, frames.length - 1)];
    updateWorkspace(setWorkspace, (current) => ({
      ...current,
      ...ensureSafeTiming(frames, current.ending),
    }));
    setSelectedId(next.id);
  };

  const persist = async () => {
    setBusy(true);
    setMessage('');
    try {
      const previousPublishedId = savedWorkspaces.find((item) => item.id === workspace.id)
        ?.lifecycle?.published_command;
      const saved = await apiFetch(`/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}`, {
        method: 'PUT',
        body: JSON.stringify({
          ...workspace,
          editor: { ...workspace.editor, selected_keyframe_id: selectedId, playback_time_seconds: playbackTime, is_playing: false },
        }),
      });
      setWorkspace(saved);
      setSavedWorkspaces((current) => [
        ...current.filter((item) => item.id !== saved.id),
        saved,
      ].sort((a, b) => a.name.localeCompare(b.name)));
      if (previousPublishedId && !saved.lifecycle?.published_command) {
        onMotionPublished?.(null, previousPublishedId);
      }
      setMessage('Arm workspace saved.');
    } catch (error) {
      setMessage(error.message || 'Could not save this arm workspace.');
    } finally {
      setBusy(false);
    }
  };

  const testTrajectory = async () => {
    if (!canTest) return;
    setBusy(true);
    setMessage('');
    try {
      const previousPublishedId = savedWorkspaces.find((item) => item.id === workspace.id)
        ?.lifecycle?.published_command;
      await apiFetch(`/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}`, {
        method: 'PUT',
        body: JSON.stringify({
          ...workspace,
          editor: { ...workspace.editor, selected_keyframe_id: selectedId, playback_time_seconds: playbackTime, is_playing: false },
        }),
      });
      if (previousPublishedId) onMotionPublished?.(null, previousPublishedId);
      const result = await apiFetch('/api/robot/arm-target-test', {
        method: 'POST',
        body: JSON.stringify({
          targets_rad: robotTrajectory.targets
            .map((target) => target.target_rad),
          transition_seconds: workspace.keyframes.map((frame) => frame.transition_seconds),
          hold_seconds_by_target: workspace.keyframes.map((frame) => frame.hold_seconds),
          candidate_id: workspace.id,
          catalog_id: workspace.catalog_source?.id || null,
          workspace,
          hold_seconds: 0,
          confirm_robot_stationary: confirmStationary,
          confirm_arm_area_clear: confirmClear,
        }),
      });
      setWorkspace(result.workspace || workspace);
      setConfirmObserved(false);
      setObservationNotes('');
      setSavedWorkspaces((current) => current.map((item) => (
        item.id === workspace.id ? (result.workspace || workspace) : item
      )));
      setMessage(result.passed_threshold
        ? 'Physical trajectory test passed. Review and approve it before publishing.'
        : 'Physical trajectory test did not meet the measured tracking threshold.');
    } catch (error) {
      setMessage(error.message || 'Arm trajectory test failed.');
    } finally {
      setBusy(false);
    }
  };

  const approveTrajectory = async () => {
    setBusy(true);
    try {
      const approved = await apiFetch(`/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}/approve`, {
        method: 'POST',
        body: JSON.stringify({
          teacher_observation_confirmed: confirmObserved,
          observation_notes: observationNotes.trim(),
        }),
      });
      setWorkspace(approved);
      setSavedWorkspaces((current) => current.map((item) => (
        item.id === approved.id ? approved : item
      )));
      setMessage('Teacher approval recorded. The motion is approved but not yet published to student Blocks/IDE.');
    } catch (error) {
      setMessage(error.message || 'Could not approve this arm trajectory.');
    } finally {
      setBusy(false);
    }
  };

  const publishTrajectory = async () => {
    setBusy(true);
    try {
      const result = await apiFetch(`/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}/publish`, {
        method: 'POST',
      });
      setWorkspace(result.workspace);
      setSavedWorkspaces((current) => current.map((item) => (
        item.id === result.workspace.id ? result.workspace : item
      )));
      onMotionPublished?.(result.motion, null);
      setMessage('Published to student Blocks/IDE. Robot execution still requires the teacher-reviewed classroom workflow.');
    } catch (error) {
      setMessage(error.message || 'Could not publish this arm motion.');
    } finally {
      setBusy(false);
    }
  };

  const exportWorkspaces = async (includeAll = false) => {
    setBusy(true);
    setMessage('');
    try {
      const saved = await apiFetch(`/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}`, {
        method: 'PUT',
        body: JSON.stringify({
          ...workspace,
          editor: { ...workspace.editor, selected_keyframe_id: selectedId, playback_time_seconds: playbackTime, is_playing: false },
        }),
      });
      setWorkspace(saved);
      const nextWorkspaces = [
        ...savedWorkspaces.filter((item) => item.id !== saved.id),
        saved,
      ].sort((a, b) => a.name.localeCompare(b.name));
      setSavedWorkspaces(nextWorkspaces);
      const workspaceIds = includeAll
        ? nextWorkspaces.map((item) => item.id)
        : [saved.id];
      const exported = await apiFetch('/api/robot/arm-workspaces/export', {
        method: 'POST',
        body: JSON.stringify({ workspace_ids: workspaceIds }),
      });
      saveJsonFile(
        includeAll ? 'arm-motion-workspaces.json' : `${saved.id}.json`,
        { export_token: exported.export_token, workspaces: exported.workspaces },
      );
      setMessage(`Exported ${exported.workspaces.length} server-authenticated workspace${exported.workspaces.length === 1 ? '' : 's'}.`);
    } catch (error) {
      setMessage(error.message || 'Could not export the arm workspace.');
    } finally {
      setBusy(false);
    }
  };

  const downloadTestEvidence = async () => {
    setBusy(true);
    setMessage('');
    try {
      const evidence = await apiFetch(
        `/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}/evidence`,
      );
      saveJsonFile(`${workspace.id}-test-evidence.json`, evidence);
      setMessage('Downloaded the complete physical test evidence.');
    } catch (error) {
      setMessage(error.message || 'Could not download physical test evidence.');
    } finally {
      setBusy(false);
    }
  };

  const importWorkspace = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setBusy(true);
    try {
      const parsed = JSON.parse(await file.text());
      const workspaces = Array.isArray(parsed.workspaces)
        ? parsed.workspaces
        : [parsed.workspace || parsed];
      const result = await apiFetch('/api/robot/arm-workspaces/import', {
        method: 'POST',
        body: JSON.stringify({ workspaces, export_token: parsed.export_token || null }),
      });
      const imported = normalizeArmMotionWorkspace(result.workspaces[0]);
      const importedWorkspaces = result.workspaces.map(normalizeArmMotionWorkspace);
      setWorkspace(imported);
      setSavedWorkspaces((current) => [
        ...current.filter((item) => !importedWorkspaces.some((entry) => entry.id === item.id)),
        ...importedWorkspaces,
      ].sort((a, b) => a.name.localeCompare(b.name)));
      setSelectedId(imported.editor?.selected_keyframe_id || imported.keyframes[0].id);
      result.motions?.forEach((motion) => onMotionPublished?.(motion, null));
      setMessage(`Imported ${result.workspaces.length} arm workspace${result.workspaces.length === 1 ? '' : 's'}.`);
    } catch (error) {
      setMessage(error.message || 'The selected arm workspace file is invalid.');
    } finally {
      event.target.value = '';
      setBusy(false);
    }
  };

  const dragJoint = (jointName, delta) => {
    const index = G1_ARM_JOINT_NAMES.indexOf(jointName);
    if (index < 0) return;
    setPlaying(false);
    const keyframeTime = [...previewFrames].reverse()
      .find((frame) => frame.keyframe_id === selectedFrame.id)?.time;
    if (Number.isFinite(keyframeTime)) setPlaybackTime(keyframeTime);
    updateWorkspace(setWorkspace, (current) => {
      const frames = current.keyframes.map((frame) => {
        if (frame.id !== selectedId) return frame;
        const target = frame.target_rad.map((position, jointIndex) => (
          jointIndex === index
            ? clampG1ArmJointPosition(index, position + delta)
            : position
        ));
        return { ...frame, target_rad: target };
      });
      return { ...current, ...ensureSafeTiming(frames, current.ending) };
    });
  };

  const selectKeyframe = (frame) => {
    setSelectedId(frame.id);
    const time = previewFrames.find((sample) => sample.keyframe_id === frame.id)?.time ?? 0;
    setPlaybackTime(time);
    setWorkspace((current) => ({
      ...current,
      editor: { ...current.editor, selected_keyframe_id: frame.id, playback_time_seconds: time, is_playing: false },
    }));
  };

  return (
    <div
      data-testid={fullPage ? 'arm-motion-planner-viewport' : undefined}
      className={fullPage
        ? 'fixed inset-0 z-[120] flex flex-col overflow-hidden bg-slate-50'
        : 'fixed inset-0 z-[120] flex items-center justify-center bg-slate-950/75 p-2 sm:p-5'}
      role={fullPage ? undefined : 'presentation'}
    >
      <section
        data-testid={fullPage ? 'arm-motion-planner-page' : undefined}
        className={`arm-motion-planner ${fullPage
          ? 'flex h-full min-h-0 w-full flex-col overflow-hidden bg-slate-50'
          : 'flex h-[96dvh] w-full max-w-7xl flex-col overflow-hidden rounded-xl border border-slate-300 bg-slate-50 shadow-2xl'}`}
        role={fullPage ? undefined : 'dialog'}
        aria-modal={fullPage ? undefined : 'true'}
        aria-label="G1 upper-body motion planner"
        style={{ colorScheme: 'light' }}
      >
        <header className="flex items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3">
          <div className="min-w-0 flex-1">
            <label htmlFor="arm-motion-name" className="sr-only">Motion name</label>
            <input
              id="arm-motion-name"
              value={workspace.name}
              onChange={(event) => updateWorkspace(setWorkspace, (current) => ({
                ...current,
                name: event.target.value.slice(0, 120),
              }))}
              className="w-full truncate bg-transparent text-lg font-bold text-slate-900 outline-none"
            />
            <p id="arm-motion-planner-title" className="text-xs text-slate-600">
              G1 upper-body motion planner · teacher workspace
              {workspace.catalog_source && ` · ${workspace.catalog_source.label}`}
            </p>
          </div>
          <label className="min-w-32 text-xs text-slate-600 sm:min-w-48">
            Saved motions
            <select
              value={workspace.id}
              onChange={(event) => {
                const next = savedWorkspaces.find((item) => item.id === event.target.value);
                if (!next) return;
                const normalizedNext = normalizeArmMotionWorkspace(next);
                setWorkspace(normalizedNext);
                setSelectedId(normalizedNext.editor?.selected_keyframe_id || normalizedNext.keyframes[0].id);
                setPlaybackTime(normalizedNext.editor?.playback_time_seconds || 0);
                setConfirmObserved(false);
                setObservationNotes('');
              }}
              className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-900"
            >
              {!savedWorkspaces.some((item) => item.id === workspace.id)
                && <option value={workspace.id}>Unsaved motion</option>}
              {savedWorkspaces.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <button
            type="button"
            onClick={() => {
              const next = createArmMotionWorkspace();
              next.name = `Untitled arm motion ${savedWorkspaces.length + 1}`;
              setWorkspace(next);
              setSelectedId(next.keyframes[0].id);
              setPlaybackTime(0);
              setConfirmObserved(false);
              setObservationNotes('');
              setMessage('');
            }}
            className="rounded border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
          >
            New motion
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label={fullPage ? 'Return to teacher workspace' : 'Close arm motion planner'}
            className="rounded-md p-2 text-slate-600 hover:bg-slate-100"
          >
            <X size={20} />
          </button>
        </header>

        <div className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto lg:grid-cols-[minmax(0,1.4fr)_minmax(340px,0.8fr)] lg:grid-rows-[minmax(0,1fr)_auto] lg:overflow-hidden">
          <div className="relative min-h-[360px] bg-[radial-gradient(ellipse_at_50%_42%,#263a4d_0%,#111c2a_72%)] lg:col-start-1 lg:row-start-1 lg:min-h-0">
            <ArmUpperBodyPreview3D
              targets={currentPreviewFrame.joints_rad}
              onJointChange={dragJoint}
            />
            <div className="absolute bottom-3 left-3 right-3 rounded-xl border border-white/10 bg-slate-950/80 p-3 text-white shadow-xl backdrop-blur-sm">
              <div className="flex items-center justify-between gap-3 text-xs">
                <span>Preview · {workspace.preview_sample_hz} samples/sec · robot test fixed at 50 Hz</span>
                <span>{playbackTime.toFixed(2)} / {duration.toFixed(2)} sec</span>
              </div>
              <input
                type="range"
                min="0"
                max={Math.max(duration, 0.01)}
                step="0.01"
                value={Math.min(playbackTime, duration)}
                aria-label="Scrub arm motion preview"
                onChange={(event) => {
                  setPlaying(false);
                  setPlaybackTime(Number(event.target.value));
                }}
                className="mt-2 w-full accent-cyan-400"
              />
              <div className="mt-2 flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    if (playbackTime >= duration) setPlaybackTime(0);
                    setPlaying((current) => !current);
                  }}
                  className="flex items-center gap-1 rounded bg-cyan-700 px-3 py-1.5 text-xs font-semibold"
                >
                  {playing ? <Pause size={14} /> : <Play size={14} />}
                  {playing ? 'Pause' : 'Play'}
                </button>
                <span className="text-[11px] text-slate-300">
                  Sample {previewFrames.indexOf(currentPreviewFrame) + 1} of {previewFrames.length}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    const promoted = promoteArmMotionFrame(workspace, currentPreviewFrame);
                    setWorkspace(promoted);
                    setSelectedId(promoted.editor.selected_keyframe_id);
                    setMessage('Generated sample promoted to an editable keyframe.');
                  }}
                  disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES}
                  className="ml-auto rounded border border-cyan-300/50 px-2 py-1 text-[11px] disabled:opacity-40"
                >
                  Edit this generated sample
                </button>
              </div>
            </div>
          </div>

          <aside className="flex min-h-0 flex-col gap-3 overflow-y-auto border-t border-slate-200 bg-white p-3 lg:col-start-2 lg:row-start-1 lg:border-l lg:border-t-0">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-slate-900">Pose controls</h2>
              <span className="text-xs text-slate-500">Pose {safeSelectedIndex + 1} of {workspace.keyframes.length}</span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-xs font-medium text-slate-700">
                Transition (seconds)
                <input
                  type="number" min={minimumArmTransitionSeconds(
                    safeSelectedIndex > 0 ? workspace.keyframes[safeSelectedIndex - 1].target_rad : DEFAULT_ARM_POSE_RAD,
                    selectedFrame.target_rad,
                  ).toFixed(2)}
                  max="3600" step="0.1" value={selectedFrame.transition_seconds}
                  onChange={(event) => updateFrame('transition_seconds', event.target.valueAsNumber)}
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-900"
                />
              </label>
              <label className="text-xs font-medium text-slate-700">
                {safeSelectedIndex === workspace.keyframes.length - 1
                  ? 'Hold final pose before release (seconds)'
                  : 'Hold pose (seconds)'}
                <input
                  type="number" min="0" max="3600" step="0.1" value={selectedFrame.hold_seconds}
                  onChange={(event) => updateFrame('hold_seconds', event.target.valueAsNumber)}
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-900"
                />
              </label>
            </div>
            <p className="text-[11px] text-slate-500">
              Minimum safe transition: {minimumArmTransitionSeconds(
                safeSelectedIndex > 0 ? workspace.keyframes[safeSelectedIndex - 1].target_rad : DEFAULT_ARM_POSE_RAD,
                selectedFrame.target_rad,
              ).toFixed(2)} seconds (0.5 rad/s joint-speed ceiling).
            </p>

            <div className="grid grid-cols-2 gap-x-3 gap-y-2">
              {JOINT_LABELS.map((label, jointIndex) => {
                const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
                const value = selectedFrame.target_rad[jointIndex];
                return (
                  <label key={G1_ARM_JOINT_NAMES[jointIndex]} className="text-[11px] font-medium text-slate-700">
                    <span className="flex justify-between gap-1"><span>{label}</span><span>{value.toFixed(2)} rad</span></span>
                    <input
                      type="range" min={minimum} max={maximum} step="0.01" value={value}
                      aria-label={`${label} target in radians`}
                      onChange={(event) => changePoseJoint(jointIndex, Number(event.target.value))}
                      className="w-full accent-cyan-700"
                    />
                    <input
                      type="number" min={minimum} max={maximum} step="0.01" value={value}
                      onChange={(event) => changePoseJoint(jointIndex, event.target.valueAsNumber)}
                      className="w-full rounded border border-slate-300 bg-white px-2 py-1 text-slate-900"
                    />
                  </label>
                );
              })}
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-xs font-medium text-slate-700">
                Preview sample density
                <select
                  value={workspace.preview_sample_hz}
                  onChange={(event) => updateWorkspace(setWorkspace, (current) => ({
                    ...current, preview_sample_hz: Number(event.target.value),
                  }))}
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-900"
                >
                  {ARM_PREVIEW_SAMPLE_RATES_HZ.map((rate) => <option key={rate} value={rate}>{rate} Hz</option>)}
                </select>
              </label>
              <p className="self-end rounded-md border border-sky-200 bg-sky-50 p-2 text-xs font-medium text-sky-950">
                The arms hold the final pose for the duration above, then release control in that pose.
              </p>
            </div>
          </aside>
          <section aria-label="Motion storyboard" className="min-w-0 border-t border-slate-200 bg-slate-50 p-3 lg:col-span-2 lg:row-start-2">
            <div className="flex flex-wrap items-center gap-1.5">
              <h2 className="mr-auto text-sm font-bold text-slate-900">Motion timeline</h2>
              <span className="mr-2 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-semibold text-slate-800">{workspace.keyframes.length}/{ARM_MAX_KEYFRAMES} poses</span>
              <button type="button" onClick={() => addFrame(false)} disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES} className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"><Plus size={14} /> Add pose</button>
              <button type="button" onClick={() => addFrame(true)} disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES} className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"><Copy size={13} /> Duplicate</button>
              <button type="button" onClick={() => moveFrame(-1)} disabled={safeSelectedIndex === 0} aria-label="Move pose earlier" className="rounded-md border border-slate-300 bg-white p-1.5 text-slate-800 hover:bg-slate-100 disabled:opacity-40"><ArrowUp size={14} /></button>
              <button type="button" onClick={() => moveFrame(1)} disabled={safeSelectedIndex === workspace.keyframes.length - 1} aria-label="Move pose later" className="rounded-md border border-slate-300 bg-white p-1.5 text-slate-800 hover:bg-slate-100 disabled:opacity-40"><ArrowDown size={14} /></button>
              <button type="button" onClick={removeFrame} disabled={workspace.keyframes.length <= 1} className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-white px-2.5 py-1.5 text-xs text-rose-700 hover:bg-rose-50 disabled:opacity-40"><Trash2 size={13} /> Delete</button>
            </div>
            <div className="mt-2 flex gap-2 overflow-x-auto pb-1">
              {workspace.keyframes.map((frame, index) => (
                <button
                  type="button"
                  key={frame.id}
                  onClick={() => selectKeyframe(frame)}
                  aria-pressed={frame.id === selectedId}
                  className={`min-w-36 rounded-lg border px-3 py-2 text-left text-xs shadow-sm transition-colors ${frame.id === selectedId ? 'border-cyan-700 bg-cyan-50 ring-1 ring-cyan-700/20' : 'border-slate-200 bg-white hover:border-slate-400'}`}
                >
                  <span className="block font-semibold text-slate-900">Pose {index + 1}</span>
                  <span className="mt-1 block text-[10px] text-slate-600">{frame.transition_seconds.toFixed(1)}s move <span aria-hidden="true">·</span> {frame.hold_seconds.toFixed(1)}s hold</span>
                </button>
              ))}
            </div>
          </section>
        </div>

        <footer className="border-t border-slate-200 bg-white p-3">
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={persist} disabled={busy} className="inline-flex items-center gap-1 rounded bg-slate-800 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"><Save size={14} /> Save</button>
            <button type="button" onClick={() => exportWorkspaces(false)} disabled={busy} className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs disabled:opacity-50"><Download size={14} /> Export workspace</button>
            <button
              type="button"
              onClick={() => exportWorkspaces(true)}
              disabled={busy}
              className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs disabled:opacity-50"
            >
              <Download size={14} /> Export all
            </button>
            {workspace.lifecycle?.test_evidence && (
              <button type="button" onClick={downloadTestEvidence} disabled={busy} className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs disabled:opacity-50">
                <Download size={14} /> Test evidence
              </button>
            )}
            <button type="button" onClick={() => fileInputRef.current?.click()} disabled={busy} className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs"><Upload size={14} /> Import</button>
            <input ref={fileInputRef} type="file" accept="application/json,.json" onChange={importWorkspace} className="hidden" />
            <span className="ml-auto text-[11px] text-slate-600">
              {workspace.lifecycle?.test_status === 'passed'
                ? (workspace.lifecycle.approved ? 'Teacher approved' : 'Test passed · approval required')
                : workspace.lifecycle?.test_status === 'failed' ? 'Physical test failed' : 'Not physically tested'}
            </span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <label className="flex items-start gap-1.5 text-[11px] text-slate-700">
              <input type="checkbox" checked={confirmStationary} onChange={(event) => setConfirmStationary(event.target.checked)} disabled={busy} />
              Robot is upright and standing still.
            </label>
            <label className="flex items-start gap-1.5 text-[11px] text-slate-700">
              <input type="checkbox" checked={confirmClear} onChange={(event) => setConfirmClear(event.target.checked)} disabled={busy} />
              Arm area is clear; I am supervising.
            </label>
            <button type="button" onClick={testTrajectory} disabled={!canTest} className="rounded bg-amber-800 px-3 py-2 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40">
              {busy ? 'Working…' : 'Test full trajectory on robot'}
            </button>
            {workspace.lifecycle?.test_status === 'passed' && (
              <div className="flex min-w-full flex-wrap items-start gap-2 rounded border border-emerald-200 bg-emerald-50 p-2 text-[11px] text-emerald-950">
                <label className="flex max-w-2xl items-start gap-1.5">
                  <input
                    type="checkbox"
                    checked={confirmObserved}
                    onChange={(event) => setConfirmObserved(event.target.checked)}
                    disabled={busy || workspace.lifecycle?.approved}
                  />
                  I personally observed this full physical motion; it completed as expected without collision, unexpected movement, or balance instability.
                </label>
                <label className="min-w-[220px] flex-1">
                  Teacher observation notes (optional)
                  <textarea
                    maxLength={1000}
                    value={observationNotes}
                    onChange={(event) => setObservationNotes(event.target.value)}
                    disabled={busy || workspace.lifecycle?.approved}
                    className="mt-1 w-full rounded border border-emerald-200 bg-white px-2 py-1.5"
                    rows={2}
                  />
                </label>
              </div>
            )}
            <button
              type="button"
              onClick={approveTrajectory}
              disabled={busy || workspace.lifecycle?.test_status !== 'passed' || workspace.lifecycle?.approved || !confirmObserved}
              className="inline-flex items-center gap-1 rounded border border-emerald-700 px-3 py-2 text-xs font-semibold text-emerald-900 disabled:opacity-40"
            >
              <Check size={14} /> Approve motion
            </button>
            <button
              type="button"
              onClick={publishTrajectory}
              disabled={busy || !workspace.lifecycle?.approved || Boolean(workspace.lifecycle?.published_command)}
              className="rounded border border-cyan-800 px-3 py-2 text-xs font-semibold text-cyan-900 disabled:opacity-40"
            >
              {workspace.lifecycle?.published_command ? 'Published to Blocks/IDE' : 'Publish to student Blocks/IDE'}
            </button>
          </div>
          {!connected && <p className="mt-1 text-[11px] text-slate-600">Connect the Legacy G1 SDK before the physical trajectory test.</p>}
          {blocked && <p className="mt-1 text-[11px] text-slate-600">Another robot operation is active; robot testing is disabled.</p>}
          {message && <p role="status" className="mt-2 text-xs text-slate-700">{message}</p>}
        </footer>
      </section>
    </div>
  );
}
