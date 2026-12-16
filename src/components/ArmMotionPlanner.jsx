import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowDown, ArrowUp, Check, Copy, Download, Maximize2, Minimize2, Pause, Play, Plus, Save,
  Trash2, Upload, X,
} from 'lucide-react';
import ArmUpperBodyPreview3D from './ArmUpperBodyPreview3D.jsx';
import {
  ARM_MAX_KEYFRAMES,
  ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
  ARM_PREVIEW_SAMPLE_RATES_HZ,
  ARM_SDK_TARGET_RATE_HZ,
  ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
  ARM_CONTROL_PERIOD_SECONDS,
  DEFAULT_ARM_POSE_RAD,
  G1_ARM_JOINT_NAMES,
  maximumArmMotionDelta,
  minimumArmTransitionSeconds,
  buildArmMotionFrames,
  createArmMotionWorkspace,
  defaultArmTransitionSeconds,
  createRobotTrajectoryTargets,
  getArmMotionSafetyDiagnostics,
  getArmMotionFrameAtTime,
  getArmMotionTimeline,
  normalizeArmMotionWorkspace,
  promoteArmMotionFrame,
  validateArmMotionWorkspace,
} from '../sim/g1ArmTrajectory.js';
import {
  clampG1ArmJointPosition,
  G1_ARM_JOINT_LIMITS,
  G1_WAIST_YAW_LIMITS,
  G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND,
  roundG1ArmJointPosition,
} from '../sim/g1ArmJointLimits.js';
import {
  isG1ArmTargetCollisionFree,
  mirrorG1ArmTarget,
  mirrorG1ArmTargetAcrossBody,
} from '../sim/g1ArmKinematics.js';

const JOINT_LABELS = [
  'Left shoulder pitch', 'Left shoulder roll', 'Left shoulder yaw', 'Left elbow', 'Left wrist roll',
  'Right shoulder pitch', 'Right shoulder roll', 'Right shoulder yaw', 'Right elbow', 'Right wrist roll',
  'Waist yaw',
];

function getMaximumJointDelta(from, to, fromWaistYawRad = 0, toWaistYawRad = 0) {
  if (
    !Array.isArray(from)
    || !Array.isArray(to)
    || from.length !== G1_ARM_JOINT_NAMES.length
    || to.length !== G1_ARM_JOINT_NAMES.length
    || from.some((position) => !Number.isFinite(position))
    || to.some((position) => !Number.isFinite(position))
  ) {
    throw new Error('Arm poses must contain ten finite joint angles.');
  }
  return maximumArmMotionDelta(from, to, fromWaistYawRad, toWaistYawRad);
}

function peakSpeedMultiplier(profile) {
  if (profile === 'smoothstep') return 1.5;
  if (profile === 'recorded_linear') return 1;
  throw new Error('Arm trajectory profile is unsupported.');
}

function minimumTransitionSeconds(from, to, profile, fromWaistYawRad = 0, toWaistYawRad = 0) {
  return minimumArmTransitionSeconds(
    from,
    to,
    profile,
    fromWaistYawRad,
    toWaistYawRad,
  );
}

function formatMinimumDuration(seconds) {
  return (Math.ceil(seconds * 1000 - 1e-9) / 1000).toFixed(3);
}

function transitionSpeedForDuration(from, to, duration, profile, fromWaistYawRad = 0, toWaistYawRad = 0) {
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error('Arm transition duration must be positive.');
  }
  const delta = getMaximumJointDelta(from, to, fromWaistYawRad, toWaistYawRad);
  return delta === 0
    ? 0
    : Math.min(
      ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
      (delta * peakSpeedMultiplier(profile)) / duration,
    );
}

function transitionDurationForSpeed(from, to, speed, profile, fromWaistYawRad = 0, toWaistYawRad = 0) {
  if (!Number.isFinite(speed) || speed <= 0 || speed > ARM_MAX_JOINT_SPEED_RAD_PER_SECOND) {
    throw new Error(`Arm transition speed must be above 0 and no greater than ${ARM_MAX_JOINT_SPEED_RAD_PER_SECOND} rad/s.`);
  }
  const duration = Math.max(
    ARM_CONTROL_PERIOD_SECONDS,
    (getMaximumJointDelta(from, to, fromWaistYawRad, toWaistYawRad) * peakSpeedMultiplier(profile)) / speed,
  );
  if (duration > 3600) {
    throw new Error('That speed would require a transition longer than 3600 seconds.');
  }
  return duration;
}

function defaultTransitionSeconds(from, to, profile, fromWaistYawRad = 0, toWaistYawRad = 0) {
  return Math.max(
    ARM_CONTROL_PERIOD_SECONDS,
    (getMaximumJointDelta(from, to, fromWaistYawRad, toWaistYawRad) * peakSpeedMultiplier(profile))
      / ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
  );
}

function diagnosticJointIndexes(diagnostic) {
  return [...new Set([
    ...diagnostic.invalidJointIndexes,
    ...diagnostic.poseCollisionJointIndexes,
    ...diagnostic.transitionCollisionJointIndexes,
    ...diagnostic.repeatCollisionJointIndexes,
    ...diagnostic.returnCollisionJointIndexes,
  ])];
}

function jointDisplayName(jointName) {
  const index = G1_ARM_JOINT_NAMES.indexOf(jointName);
  return JOINT_LABELS[index] || (jointName === 'waist_yaw_joint' ? 'Waist yaw' : jointName);
}

function describeFrameDiagnostics(diagnostic) {
  const issues = [];
  if (diagnostic.invalidJointIndexes.length) issues.push('invalid joint values');
  if (diagnostic.poseCollisionJointIndexes.length) issues.push('pose clearance');
  if (diagnostic.transitionCollisionJointIndexes.length) issues.push('incoming path');
  if (diagnostic.repeatCollisionJointIndexes.length) issues.push('gesture repeat path');
  if (diagnostic.returnCollisionJointIndexes.length) issues.push('return path');
  const jointNames = diagnosticJointIndexes(diagnostic)
    .map((index) => JOINT_LABELS[index]);
  return [
    ...issues,
    ...(jointNames.length ? [jointNames.join(', ')] : []),
  ].join(' · ');
}

function retimeTransitionAtConstantSpeed(
  previousFrom,
  previousTo,
  previousDuration,
  nextFrom,
  nextTo,
  profile,
  previousFromWaistYawRad = 0,
  previousToWaistYawRad = 0,
  nextFromWaistYawRad = 0,
  nextToWaistYawRad = 0,
) {
  const previousSpeed = transitionSpeedForDuration(
    previousFrom,
    previousTo,
    previousDuration,
    profile,
    previousFromWaistYawRad,
    previousToWaistYawRad,
  );
  return transitionDurationForSpeed(
    nextFrom,
    nextTo,
    previousSpeed || ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
    profile,
    nextFromWaistYawRad,
    nextToWaistYawRad,
  );
}

function resetLifecycle() {
  return { test_status: 'untested', test_evidence: null, approved: false, published_command: null };
}

function applyDemoTiming(workspace, keyframes = workspace.keyframes) {
  const transitions = keyframes.map((frame, index) => {
    const previous = index === 0 ? DEFAULT_ARM_POSE_RAD : keyframes[index - 1].target_rad;
    const previousWaist = index === 0 ? 0 : keyframes[index - 1].waist_yaw_rad ?? 0;
    return {
      id: workspace.transitions[index]?.id
        || `transition-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
      from_keyframe_id: index === 0 ? null : keyframes[index - 1].id,
      to_keyframe_id: frame.id,
      duration_seconds: defaultArmTransitionSeconds(
        previous,
        frame.target_rad,
        'recorded_linear',
        previousWaist,
        frame.waist_yaw_rad ?? 0,
      ),
    };
  });
  const returnFrom = workspace.return_samples?.at(-1);
  const lastFrame = keyframes.at(-1);
  return {
    ...workspace,
    motion_type: keyframes.length === 1 ? 'pose' : 'gesture',
    trajectory_profile: 'recorded_linear',
    keyframes,
    transitions,
    return_transition_seconds: defaultArmTransitionSeconds(
      returnFrom?.target_rad || lastFrame.target_rad,
      DEFAULT_ARM_POSE_RAD,
      'recorded_linear',
      returnFrom?.waist_yaw_rad ?? lastFrame.waist_yaw_rad ?? 0,
      0,
    ),
  };
}

function createDemoWorkspace(name = '') {
  const workspace = createArmMotionWorkspace(name);
  return applyDemoTiming(workspace);
}

function usesDemoTiming(workspace) {
  if (workspace.trajectory_profile !== 'recorded_linear') return false;
  const defaults = applyDemoTiming(workspace);
  return workspace.transitions.every((transition, index) => (
    Math.abs(transition.duration_seconds - defaults.transitions[index].duration_seconds) < 0.001
  )) && Math.abs(
    workspace.return_transition_seconds - defaults.return_transition_seconds,
  ) < 0.001;
}

function workspaceContentSignature(workspace) {
  return JSON.stringify([
    workspace.name,
    workspace.motion_type,
    workspace.keyframes.map((frame) => [frame.target_rad, frame.waist_yaw_rad, frame.hold_seconds]),
    workspace.transitions.map((transition) => transition.duration_seconds),
    workspace.return_samples,
    workspace.return_transition_seconds,
    workspace.trajectory_profile,
    workspace.preview_sample_hz,
    workspace.ending,
  ]);
}

function isClearanceValidationError(error) {
  return /self-collision|clearance check/i.test(error?.message || '');
}

function updateWorkspace(setWorkspace, updater, onRejected, allowClearanceOverride = false) {
  setWorkspace((current) => {
    const updated = updater(current);
    try {
      validateArmMotionWorkspace(updated);
    } catch (error) {
      if (allowClearanceOverride && isClearanceValidationError(error)) {
        queueMicrotask(() => onRejected(
          'Clearance boundary crossed for local preview only; robot execution remains blocked.',
        ));
      } else {
        queueMicrotask(() => onRejected(`Motion was not changed: ${error.message}`));
        return current;
      }
    }
    const sameTrajectory = JSON.stringify([
      current.motion_type,
      current.keyframes,
      current.transitions,
      current.return_samples,
      current.return_transition_seconds,
      current.trajectory_profile,
      current.ending,
    ]) === JSON.stringify([
      updated.motion_type,
      updated.keyframes,
      updated.transitions,
      updated.return_samples,
      updated.return_transition_seconds,
      updated.trajectory_profile,
      updated.ending,
    ]);
    return {
      ...updated,
      lifecycle: sameTrajectory ? current.lifecycle : resetLifecycle(),
      editor: { ...updated.editor, is_playing: false },
    };
  });
}

function ensureSafeTiming(
  keyframes,
  transitions,
  ending,
  returnTransitionSeconds,
  previousKeyframes = keyframes,
  trajectoryProfile = 'smoothstep',
  returnSamples = [],
) {
  let previous = DEFAULT_ARM_POSE_RAD;
  let previousWaistYawRad = 0;
  const durationByFrameId = new Map(
    transitions.map((transition) => [transition.to_keyframe_id, transition]),
  );
  const previousIndexByFrameId = new Map(
    previousKeyframes.map((frame, index) => [frame.id, index]),
  );
  const adjusted = keyframes.map((frame, index) => {
    const oldTransition = durationByFrameId.get(frame.id);
    const previousIndex = previousIndexByFrameId.get(frame.id);
    const previousFrom = Number.isInteger(previousIndex) && previousIndex > 0
      ? previousKeyframes[previousIndex - 1].target_rad
      : DEFAULT_ARM_POSE_RAD;
    const previousFromWaistYawRad = Number.isInteger(previousIndex) && previousIndex > 0
      ? previousKeyframes[previousIndex - 1].waist_yaw_rad ?? 0
      : 0;
    const previousDuration = oldTransition?.duration_seconds;
    const retimedDuration = Number.isInteger(previousIndex) && Number.isFinite(previousDuration)
      ? retimeTransitionAtConstantSpeed(
        previousFrom,
        previousKeyframes[previousIndex].target_rad,
        previousDuration,
        previous,
        frame.target_rad,
        trajectoryProfile,
        previousFromWaistYawRad,
        previousKeyframes[previousIndex]?.waist_yaw_rad ?? 0,
        previousWaistYawRad,
        frame.waist_yaw_rad ?? 0,
      )
      : defaultTransitionSeconds(
        previous,
        frame.target_rad,
        trajectoryProfile,
        previousWaistYawRad,
        frame.waist_yaw_rad ?? 0,
      );
    const duration = Math.max(
      retimedDuration,
      minimumTransitionSeconds(
      previous,
      frame.target_rad,
      trajectoryProfile,
      previousWaistYawRad,
      frame.waist_yaw_rad ?? 0,
      ),
    );
    previous = frame.target_rad;
    previousWaistYawRad = frame.waist_yaw_rad ?? 0;
    return {
      ...frame,
      transition: {
        id: oldTransition?.id || `transition-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}-${index}`,
        from_keyframe_id: index === 0 ? null : keyframes[index - 1].id,
        to_keyframe_id: frame.id,
        duration_seconds: duration,
      },
    };
  });
  const safeFrames = adjusted.map((frame) => {
    const cleanFrame = { ...frame };
    delete cleanFrame.transition;
    return cleanFrame;
  });
  let returnFromTarget = safeFrames.at(-1)?.target_rad || DEFAULT_ARM_POSE_RAD;
  let returnFromWaistYawRad = safeFrames.at(-1)?.waist_yaw_rad ?? 0;
  const safeReturnSamples = returnSamples.map((sample) => {
    const transitionSeconds = Math.max(
      sample.transition_seconds,
      minimumTransitionSeconds(
        returnFromTarget,
        sample.target_rad,
        trajectoryProfile,
        returnFromWaistYawRad,
        sample.waist_yaw_rad ?? 0,
      ),
    );
    returnFromTarget = sample.target_rad;
    returnFromWaistYawRad = sample.waist_yaw_rad ?? 0;
    return { ...sample, transition_seconds: transitionSeconds };
  });
  const lastTarget = safeFrames.at(-1)?.target_rad || DEFAULT_ARM_POSE_RAD;
  const previousLastTarget = previousKeyframes.at(-1)?.target_rad || DEFAULT_ARM_POSE_RAD;
  const previousLastWaistYawRad = previousKeyframes.at(-1)?.waist_yaw_rad ?? 0;
  const previousReturnTarget = returnSamples.at(-1)?.target_rad || previousLastTarget;
  const previousReturnWaistYawRad = returnSamples.at(-1)?.waist_yaw_rad
    ?? previousLastWaistYawRad;
  const nextReturnTarget = safeReturnSamples.at(-1)?.target_rad || lastTarget;
  const nextReturnWaistYawRad = safeReturnSamples.at(-1)?.waist_yaw_rad
    ?? safeFrames.at(-1)?.waist_yaw_rad
    ?? 0;
  const previousReturnDuration = Number.isFinite(returnTransitionSeconds)
    ? returnTransitionSeconds
    : defaultTransitionSeconds(
      previousReturnTarget,
      DEFAULT_ARM_POSE_RAD,
      trajectoryProfile,
      previousReturnWaistYawRad,
      0,
    );
  return {
    keyframes: safeFrames,
    transitions: adjusted.map(({ transition }) => transition),
    return_samples: safeReturnSamples,
    return_transition_seconds: Math.max(
      retimeTransitionAtConstantSpeed(
        previousReturnTarget,
        DEFAULT_ARM_POSE_RAD,
        previousReturnDuration,
        nextReturnTarget,
        DEFAULT_ARM_POSE_RAD,
        trajectoryProfile,
        previousReturnWaistYawRad,
        0,
        nextReturnWaistYawRad,
        0,
      ),
      minimumTransitionSeconds(
        nextReturnTarget,
        DEFAULT_ARM_POSE_RAD,
        trajectoryProfile,
        nextReturnWaistYawRad,
        0,
      ),
    ),
    ending,
  };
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
  const [workspace, setWorkspace] = useState(() => ({
    ...createDemoWorkspace(),
    name: '',
  }));
  const [numericDrafts, setNumericDrafts] = useState({});
  const [savedWorkspaces, setSavedWorkspaces] = useState([]);
  const [selectedId, setSelectedId] = useState(workspace.keyframes[0].id);
  const [playbackTime, setPlaybackTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [previewExpanded, setPreviewExpanded] = useState(false);
  const [activeArmSide, setActiveArmSide] = useState('left');
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [customTransitionsEnabled, setCustomTransitionsEnabled] = useState(false);
  const [selectedTransitionIndex, setSelectedTransitionIndex] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [confirmStationary, setConfirmStationary] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const [previewSafetyOverride, setPreviewSafetyOverride] = useState(false);
  const [confirmObserved, setConfirmObserved] = useState(false);
  const [confirmSensorDifferences, setConfirmSensorDifferences] = useState(false);
  const [testGestureRepeat, setTestGestureRepeat] = useState(false);
  const [observationNotes, setObservationNotes] = useState('');
  const backupInputRef = useRef(null);
  const lastTickRef = useRef(0);
  const initialWorkspaceRef = useRef(initialWorkspace);
  const workspaceIdRef = useRef(workspace.id);
  const previewOverrideWorkspaceIdRef = useRef(workspace.id);
  const workspaceSelectionRevisionRef = useRef(0);
  initialWorkspaceRef.current = initialWorkspace;
  workspaceIdRef.current = workspace.id;
  const selectedIndex = workspace.keyframes.findIndex((frame) => frame.id === selectedId);
  const safeSelectedIndex = Math.max(0, selectedIndex);
  const selectedFrame = workspace.keyframes[safeSelectedIndex];
  const activeArmJointIndexes = G1_ARM_JOINT_NAMES
    .map((_, index) => index)
    .filter((index) => (activeArmSide === 'left' ? index < 5 : index >= 5));
  const returnFromTarget = workspace.return_samples?.at(-1)?.target_rad
    || workspace.keyframes.at(-1).target_rad;
  const returnWaistYaw = workspace.return_samples?.at(-1)?.waist_yaw_rad
    ?? workspace.keyframes.at(-1).waist_yaw_rad
    ?? 0;
  const returnJointDelta = getMaximumJointDelta(returnFromTarget, DEFAULT_ARM_POSE_RAD, returnWaistYaw, 0);
  const returnTransitionSpeed = transitionSpeedForDuration(
    returnFromTarget,
    DEFAULT_ARM_POSE_RAD,
    workspace.return_transition_seconds,
    workspace.trajectory_profile,
    returnWaistYaw,
    0,
  );
  const sourceRecording = workspace.source_recording;
  const validationCandidate = useMemo(() => ({
    schema_version: workspace.schema_version,
    id: workspace.id,
    name: 'Safety check',
    trajectory_profile: workspace.trajectory_profile,
    motion_type: workspace.motion_type,
    keyframes: workspace.keyframes,
    transitions: workspace.transitions,
    return_samples: workspace.return_samples,
    return_transition_seconds: workspace.return_transition_seconds,
    preview_sample_hz: workspace.preview_sample_hz,
    ending: workspace.ending,
  }), [
    workspace.schema_version,
    workspace.id,
    workspace.trajectory_profile,
    workspace.motion_type,
    workspace.keyframes,
    workspace.transitions,
    workspace.return_samples,
    workspace.return_transition_seconds,
    workspace.preview_sample_hz,
    workspace.ending,
  ]);
  const workspaceSafetyError = useMemo(() => {
    try {
      validateArmMotionWorkspace(validationCandidate);
      return '';
    } catch (error) {
      return error.message;
    }
  }, [validationCandidate]);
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
          frame: `Pose ${index + 1}`,
          description: describe(detail),
        });
      });
      diagnostic.transitionCollisionDetails.forEach((detail, detailIndex) => {
        messages.push({
          key: `transition-${index}-${detailIndex}`,
          frame: `Transition ${index === 0 ? 'Start' : `Pose ${index}`} → Pose ${index + 1} at ${Math.round(detail.progress * 100)}%`,
          description: describe(detail),
        });
      });
      diagnostic.repeatCollisionDetails.forEach((detail, detailIndex) => {
        messages.push({
          key: `repeat-${index}-${detailIndex}`,
          frame: `Gesture repeat near Pose ${index + 1} at ${Math.round(detail.progress * 100)}%`,
          description: describe(detail),
        });
      });
      diagnostic.returnCollisionDetails.forEach((detail, detailIndex) => {
        messages.push({
          key: `return-${index}-${detailIndex}`,
          frame: detail.stage === 'final-alignment'
            ? 'Final return to rest'
            : `Recorded return ${detail.stage} ${detail.sample_index}`,
          description: describe(detail),
        });
      });
    });
    return messages;
  }, [safetyDiagnostics]);
  const previewFrames = useMemo(
    () => buildArmMotionFrames(workspace, {
      allowUnsafePreview: isClearanceValidationError({ message: workspaceSafetyError }),
    }),
    [workspace, workspaceSafetyError],
  );
  const timeline = useMemo(() => getArmMotionTimeline(workspace), [workspace]);
  const duration = previewFrames.at(-1)?.time || 0;
  const nearestPreviewFrame = previewFrames.reduce((nearest, frame) => (
    Math.abs(frame.time - playbackTime) < Math.abs(nearest.time - playbackTime) ? frame : nearest
  ), previewFrames[0]);
  const currentPreviewFrame = getArmMotionFrameAtTime(workspace, playbackTime) || nearestPreviewFrame;
  const workspaceCanBeSaved = !workspaceSafetyError
    && typeof workspace.name === 'string'
    && Boolean(workspace.name.trim());
  const isWorkspaceSaved = savedWorkspaces.some((item) => item.id === workspace.id);
  const savedWorkspace = savedWorkspaces.find((item) => item.id === workspace.id);
  const blankActionSignature = useMemo(
    () => workspaceContentSignature(createDemoWorkspace('')),
    [],
  );
  const hasUnsavedChanges = savedWorkspace
    ? workspaceContentSignature(savedWorkspace) !== workspaceContentSignature(workspace)
    : workspaceContentSignature(workspace) !== blankActionSignature;
  const canTest = connected && !blocked && !busy && !previewSafetyOverride && confirmStationary && confirmClear
    && workspaceCanBeSaved && isWorkspaceSaved && !hasUnsavedChanges;
  const updateMotionWorkspace = (updater, onRejected = setMessage) => updateWorkspace(
    setWorkspace,
    updater,
    onRejected,
    previewSafetyOverride,
  );
  const setNumericDraft = (key, value) => {
    setNumericDrafts((current) => ({ ...current, [key]: value }));
  };
  const discardNumericDraft = (key) => {
    setNumericDrafts((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
  };
  const commitNumericDraft = (key, normalize, commit) => {
    const raw = numericDrafts[key];
    if (raw === undefined) return;
    if (raw.trim() === '' || !Number.isFinite(Number(raw))) {
      setMessage('Enter a valid number before leaving this field.');
      discardNumericDraft(key);
      return;
    }
    commit(normalize(Number(raw)));
    discardNumericDraft(key);
  };
  const numericInputValue = (key, fallback) => numericDrafts[key] ?? String(fallback);
  const handleNumericKeyDown = (event, key) => {
    if (event.key === 'Enter') event.currentTarget.blur();
    if (event.key === 'Escape') {
      discardNumericDraft(key);
      event.currentTarget.blur();
    }
  };

  const confirmDiscardDraftChanges = () => (
    !hasUnsavedChanges || window.confirm('Discard the unsaved changes to this action?')
  );

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    const selectionRevision = workspaceSelectionRevisionRef.current;
    apiFetch('/api/robot/arm-workspaces')
      .then(({ workspaces }) => {
        if (!active) return;
        const normalizedWorkspaces = (workspaces || []).map(normalizeArmMotionWorkspace);
        setSavedWorkspaces(normalizedWorkspaces);
        if (workspaceSelectionRevisionRef.current !== selectionRevision) return;
        const existing = initialWorkspaceRef.current
          || workspaces?.find((item) => item.id === workspaceIdRef.current)
          || normalizedWorkspaces[0];
        if (!existing) return;
        const normalizedExisting = normalizeArmMotionWorkspace(existing);
        try {
          validateArmMotionWorkspace(normalizedExisting);
        } catch (error) {
          setMessage(`This saved motion is unsafe to edit or play: ${error.message}`);
          return;
        }
        setWorkspace(normalizedExisting);
        setCustomTransitionsEnabled(!usesDemoTiming(normalizedExisting));
        setSelectedId(normalizedExisting.editor?.selected_keyframe_id || normalizedExisting.keyframes[0].id);
        setPlaybackTime(Number.isFinite(normalizedExisting.editor?.playback_time_seconds)
          ? normalizedExisting.editor.playback_time_seconds
          : 0);
        setConfirmStationary(false);
        setConfirmClear(false);
        setConfirmObserved(false);
        setConfirmSensorDifferences(false);
        setTestGestureRepeat(false);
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

  useEffect(() => {
    if (previewOverrideWorkspaceIdRef.current === workspace.id) return;
    previewOverrideWorkspaceIdRef.current = workspace.id;
    setPreviewSafetyOverride(false);
  }, [workspace.id]);

  if (!open) return null;

  const changePoseJoint = (jointIndex, value) => {
    if (!Number.isFinite(value)) return;
    const requestedPosition = roundG1ArmJointPosition(jointIndex, value);
    const target = selectedFrame.target_rad.map((position, index) => (
      index === jointIndex ? clampG1ArmJointPosition(index, requestedPosition) : position
    ));
    const waistYawRad = selectedFrame.waist_yaw_rad ?? 0;
    if (!previewSafetyOverride && !isG1ArmTargetCollisionFree(target, waistYawRad)) {
      const currentPosition = selectedFrame.target_rad[jointIndex];
      let safePosition = currentPosition;
      let unsafePosition = target[jointIndex];
      for (let attempt = 0; attempt < 24; attempt += 1) {
        const midpoint = (safePosition + unsafePosition) / 2;
        const candidate = [...selectedFrame.target_rad];
        candidate[jointIndex] = midpoint;
        if (isG1ArmTargetCollisionFree(candidate, waistYawRad)) safePosition = midpoint;
        else unsafePosition = midpoint;
      }
      let candidatePosition = roundG1ArmJointPosition(jointIndex, safePosition);
      const direction = Math.sign(candidatePosition - currentPosition);
      for (let attempt = 0; attempt < 600 && direction !== 0; attempt += 1) {
        const candidate = [...selectedFrame.target_rad];
        candidate[jointIndex] = candidatePosition;
        if (isG1ArmTargetCollisionFree(candidate, waistYawRad)) break;
        candidatePosition = roundG1ArmJointPosition(
          jointIndex,
          candidatePosition - direction * 0.01,
        );
      }
      target[jointIndex] = candidatePosition;
      if (
        target[jointIndex] === currentPosition
        || !isG1ArmTargetCollisionFree(target, waistYawRad)
      ) {
        setMessage('That joint cannot move farther in that direction without a collision.');
        return;
      }
      setMessage('Joint value limited to the nearest collision-free position.');
    }
    updateMotionWorkspace((current) => {
      const frames = current.keyframes.map((frame, index) => (
        index === safeSelectedIndex ? { ...frame, target_rad: target } : frame
      ));
      const safe = ensureSafeTiming(
        frames,
        current.transitions,
        current.ending,
        current.return_transition_seconds,
        current.keyframes,
        current.trajectory_profile,
        current.return_samples,
      );
      return { ...current, ...safe };
    }, setMessage);
  };

  const applyMirroredPoseTarget = (target, successMessage) => {
    const waistYawRad = selectedFrame.waist_yaw_rad ?? 0;
    if (!previewSafetyOverride && !isG1ArmTargetCollisionFree(target, waistYawRad)) {
      setMessage('That mirrored pose would move an arm through the robot. The pose was not changed.');
      return;
    }
    updateMotionWorkspace((current) => {
      const frames = current.keyframes.map((frame) => (
        frame.id === selectedFrame.id ? { ...frame, target_rad: target } : frame
      ));
      return {
        ...current,
        ...ensureSafeTiming(
          frames,
          current.transitions,
          current.ending,
          current.return_transition_seconds,
          current.keyframes,
          current.trajectory_profile,
          current.return_samples,
        ),
      };
    }, setMessage);
    setMessage(successMessage);
  };

  const mirrorSelectedArm = (sourceSide) => {
    applyMirroredPoseTarget(
      mirrorG1ArmTarget(selectedFrame.target_rad, sourceSide),
      `Mirrored ${sourceSide} arm to ${sourceSide === 'left' ? 'right' : 'left'} arm in this pose.`,
    );
  };

  const mirrorSelectedPose = () => {
    applyMirroredPoseTarget(
      mirrorG1ArmTargetAcrossBody(selectedFrame.target_rad),
      `Mirrored both arms in pose ${safeSelectedIndex + 1}.`,
    );
  };

  const changePoseWaistYaw = (value) => {
    if (!Number.isFinite(value)) return;
    setPlaying(false);
    const currentPosition = selectedFrame.waist_yaw_rad ?? 0;
    const requestedPosition = Math.max(
      G1_WAIST_YAW_LIMITS[0],
      Math.min(G1_WAIST_YAW_LIMITS[1], Math.round(value * 100) / 100),
    );
    let safePosition = requestedPosition;
    if (
      !previewSafetyOverride
      &&
      !isG1ArmTargetCollisionFree(selectedFrame.target_rad, requestedPosition)
    ) {
      let safe = currentPosition;
      let unsafe = requestedPosition;
      for (let attempt = 0; attempt < 24; attempt += 1) {
        const midpoint = (safe + unsafe) / 2;
        if (isG1ArmTargetCollisionFree(selectedFrame.target_rad, midpoint)) safe = midpoint;
        else unsafe = midpoint;
      }
      safePosition = Math.max(
        G1_WAIST_YAW_LIMITS[0],
        Math.min(G1_WAIST_YAW_LIMITS[1], Math.round(safe * 100) / 100),
      );
      if (
        safePosition === currentPosition
        || !isG1ArmTargetCollisionFree(selectedFrame.target_rad, safePosition)
      ) {
        setMessage('Waist yaw cannot move farther in that direction without an arm collision.');
        return;
      }
      setMessage('Waist yaw limited to the nearest collision-free position.');
    }
    updateMotionWorkspace((current) => {
      const frames = current.keyframes.map((frame, index) => (
        index === safeSelectedIndex ? { ...frame, waist_yaw_rad: safePosition } : frame
      ));
      return {
        ...current,
        ...ensureSafeTiming(
          frames,
          current.transitions,
          current.ending,
          current.return_transition_seconds,
          current.keyframes,
          current.trajectory_profile,
          current.return_samples,
        ),
      };
    }, setMessage);
  };

  const updateFrame = (key, value) => {
    if (!Number.isFinite(value)) return;
    const boundedValue = Math.min(3600, Math.max(0, value));
    updateMotionWorkspace((current) => ({
      ...current,
      keyframes: current.keyframes.map((frame, index) => (
        index === safeSelectedIndex
          ? { ...frame, [key]: boundedValue }
          : frame
      )),
    }), setMessage);
  };

  const updateTransition = (index, value) => {
    if (!Number.isFinite(value)) return;
    setCustomTransitionsEnabled(true);
    updateMotionWorkspace((current) => {
      const previousTarget = index > 0
        ? current.keyframes[index - 1].target_rad
        : DEFAULT_ARM_POSE_RAD;
      const previousWaistYawRad = index > 0
        ? current.keyframes[index - 1].waist_yaw_rad ?? 0
        : 0;
      const minimum = minimumTransitionSeconds(
        previousTarget,
        current.keyframes[index].target_rad,
        current.trajectory_profile,
        previousWaistYawRad,
        current.keyframes[index].waist_yaw_rad ?? 0,
      );
      const boundedValue = Math.min(3600, Math.max(minimum, value));
      const transitions = current.transitions.map((item, transitionIndex) => (
        transitionIndex === index
          ? { ...item, duration_seconds: boundedValue }
          : item
      ));
      return { ...current, transitions };
    }, setMessage);
  };

  const updateTransitionSpeed = (index, speed) => {
    if (!Number.isFinite(speed)) return;
    setCustomTransitionsEnabled(true);
    const from = index > 0
      ? workspace.keyframes[index - 1].target_rad
      : DEFAULT_ARM_POSE_RAD;
    const fromWaistYawRad = index > 0
      ? workspace.keyframes[index - 1].waist_yaw_rad ?? 0
      : 0;
    const toWaistYawRad = workspace.keyframes[index].waist_yaw_rad ?? 0;
    const minimumSpeed = Math.max(
      Number.EPSILON,
      transitionSpeedForDuration(
        from,
        workspace.keyframes[index].target_rad,
        3600,
        workspace.trajectory_profile,
        fromWaistYawRad,
        toWaistYawRad,
      ),
    );
    const boundedSpeed = Math.min(
      ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
      Math.max(minimumSpeed, speed),
    );
    const duration = transitionDurationForSpeed(
      from,
      workspace.keyframes[index].target_rad,
      boundedSpeed,
      workspace.trajectory_profile,
      fromWaistYawRad,
      toWaistYawRad,
    );
    updateMotionWorkspace((current) => ({
      ...current,
      transitions: current.transitions.map((transition, transitionIndex) => (
        transitionIndex === index
          ? { ...transition, duration_seconds: duration }
          : transition
      )),
    }), setMessage);
  };

  const updateReturnTransition = (value) => {
    if (!Number.isFinite(value)) return;
    setCustomTransitionsEnabled(true);
    const from = returnFromTarget;
    const fromWaistYawRad = returnWaistYaw;
    const minimum = minimumTransitionSeconds(
      from,
      DEFAULT_ARM_POSE_RAD,
      workspace.trajectory_profile,
      fromWaistYawRad,
      0,
    );
    updateMotionWorkspace((current) => ({
      ...current,
      return_transition_seconds: Math.min(3600, Math.max(minimum, value)),
    }), setMessage);
  };

  const updateReturnTransitionSpeed = (speed) => {
    if (!Number.isFinite(speed)) return;
    setCustomTransitionsEnabled(true);
    const from = returnFromTarget;
    const fromWaistYawRad = returnWaistYaw;
    const minimumSpeed = Math.max(
      Number.EPSILON,
      transitionSpeedForDuration(
        from,
        DEFAULT_ARM_POSE_RAD,
        3600,
        workspace.trajectory_profile,
        fromWaistYawRad,
        0,
      ),
    );
    const boundedSpeed = Math.min(
      ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
      Math.max(minimumSpeed, speed),
    );
    updateMotionWorkspace((current) => ({
      ...current,
      return_transition_seconds: transitionDurationForSpeed(
        from,
        DEFAULT_ARM_POSE_RAD,
        boundedSpeed,
        workspace.trajectory_profile,
        fromWaistYawRad,
        0,
      ),
    }), setMessage);
  };

  const selectMotionType = (motionType) => {
    if (motionType === workspace.motion_type) return;
    if (motionType === 'pose') {
      if (workspace.keyframes.length > 1 && !window.confirm(
        'Create a pose from the selected frame? Other gesture frames will be discarded, and the pose will need a new physical test and teacher approval.',
      )) return;
      const frame = selectedFrame;
      const transition = workspace.transitions[safeSelectedIndex];
      updateMotionWorkspace((current) => ({
        ...current,
        motion_type: 'pose',
        ...ensureSafeTiming(
          [frame],
          [transition],
          current.ending,
          current.return_transition_seconds,
          current.keyframes,
          current.trajectory_profile,
          current.return_samples,
        ),
      }), setMessage);
      setSelectedId(frame.id);
      setPlaybackTime(0);
      return;
    }

    if (workspace.keyframes.length > 1) {
      updateWorkspace(
        setWorkspace,
        (current) => ({ ...current, motion_type: 'gesture' }),
        setMessage,
      );
      return;
    }
    const first = workspace.keyframes[0];
    const second = {
      id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
      target_rad: [...DEFAULT_ARM_POSE_RAD],
      waist_yaw_rad: 0,
      hold_seconds: 1,
    };
    const frames = [first, second];
    const transitions = [
      workspace.transitions[0],
      {
        id: `transition-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
        from_keyframe_id: first.id,
        to_keyframe_id: second.id,
        duration_seconds: defaultTransitionSeconds(
          first.target_rad,
          second.target_rad,
          workspace.trajectory_profile,
          first.waist_yaw_rad ?? 0,
          second.waist_yaw_rad ?? 0,
        ),
      },
    ];
    updateMotionWorkspace((current) => ({
      ...current,
      motion_type: 'gesture',
      ...ensureSafeTiming(
        frames,
        transitions,
        current.ending,
        current.return_transition_seconds,
        current.keyframes,
        current.trajectory_profile,
        current.return_samples,
      ),
    }), setMessage);
  };

  const addFrame = (duplicate = false) => {
    if (workspace.keyframes.length >= ARM_MAX_KEYFRAMES) return;
    const source = selectedFrame;
    const newFrame = {
      id: `keyframe-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
      target_rad: duplicate ? [...source.target_rad] : [...DEFAULT_ARM_POSE_RAD],
      waist_yaw_rad: duplicate ? source.waist_yaw_rad ?? 0 : 0,
      hold_seconds: 1,
    };
    const frames = [...workspace.keyframes];
    const nextIndex = safeSelectedIndex + 1;
    frames.splice(nextIndex, 0, newFrame);
    const transitions = [...workspace.transitions];
    const previousTarget = nextIndex > 0
      ? frames[nextIndex - 1].target_rad
      : DEFAULT_ARM_POSE_RAD;
    transitions.splice(nextIndex, 0, {
      id: `transition-${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`,
      from_keyframe_id: null,
      to_keyframe_id: newFrame.id,
      duration_seconds: defaultArmTransitionSeconds(
        previousTarget,
        newFrame.target_rad,
        workspace.trajectory_profile,
        frames[nextIndex - 1]?.waist_yaw_rad ?? 0,
        newFrame.waist_yaw_rad,
      ),
    });
    updateMotionWorkspace((current) => ({
      ...current,
      motion_type: 'gesture',
      ...ensureSafeTiming(
        frames,
        transitions,
        current.ending,
        current.return_transition_seconds,
        current.keyframes,
        current.trajectory_profile,
        current.return_samples,
      ),
    }), setMessage);
    setSelectedId(newFrame.id);
  };

  const moveFrame = (offset) => {
    const nextIndex = safeSelectedIndex + offset;
    if (nextIndex < 0 || nextIndex >= workspace.keyframes.length) return;
    updateMotionWorkspace((current) => {
      const frames = [...current.keyframes];
      [frames[safeSelectedIndex], frames[nextIndex]] = [frames[nextIndex], frames[safeSelectedIndex]];
      return {
        ...current,
        ...ensureSafeTiming(
          frames,
          current.transitions,
          current.ending,
          current.return_transition_seconds,
          current.keyframes,
          current.trajectory_profile,
          current.return_samples,
        ),
      };
    }, setMessage);
  };

  const removeFrame = () => {
    if (workspace.keyframes.length <= 1) return;
    const frames = workspace.keyframes.filter((frame) => frame.id !== selectedId);
    const transitions = workspace.transitions.filter((transition) => transition.to_keyframe_id !== selectedId);
    const next = frames[Math.min(safeSelectedIndex, frames.length - 1)];
    updateMotionWorkspace((current) => ({
      ...current,
      motion_type: frames.length === 1 ? 'pose' : 'gesture',
      ...ensureSafeTiming(
        frames,
        transitions,
        current.ending,
        current.return_transition_seconds,
        current.keyframes,
        current.trajectory_profile,
        current.return_samples,
      ),
    }), setMessage);
    setSelectedId(next.id);
  };

  const persist = async () => {
    if (!workspace.name.trim()) {
      setMessage('Name this action before saving it.');
      return;
    }
    if (workspaceSafetyError) {
      setMessage(`This draft cannot be saved until its targets and paths pass safety checks: ${workspaceSafetyError}`);
      return;
    }
    setBusy(true);
    setMessage('');
    try {
      const previousPublishedId = savedWorkspaces.find((item) => item.id === workspace.id)
        ?.lifecycle?.published_command;
      const saved = await apiFetch(`/api/robot/arm-workspaces/${encodeURIComponent(workspace.id)}`, {
        method: 'PUT',
        body: JSON.stringify({
          ...workspace,
          name: workspace.name.trim(),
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
      setMessage('Draft saved to your Action library.');
    } catch (error) {
      setMessage(error.message || 'Could not save this arm workspace.');
    } finally {
      setBusy(false);
    }
  };

  const deleteSavedAction = async () => {
    if (!savedWorkspace) return;
    const publishedId = savedWorkspace.lifecycle?.published_command;
    const details = [
      `Delete "${savedWorkspace.name}" from your Action library?`,
      publishedId ? 'Its published student action will also be removed.' : '',
      hasUnsavedChanges ? 'Unsaved edits to this action will be discarded.' : '',
    ].filter(Boolean).join('\n\n');
    if (!window.confirm(details)) return;

    setBusy(true);
    setMessage('');
    try {
      const result = await apiFetch(
        `/api/robot/arm-workspaces/${encodeURIComponent(savedWorkspace.id)}`,
        { method: 'DELETE' },
      );
      setSavedWorkspaces((current) => current.filter((item) => item.id !== result.id));
      if (result.published_motion_id) onMotionPublished?.(null, result.published_motion_id);
      workspaceSelectionRevisionRef.current += 1;
      const next = createDemoWorkspace('');
      setCustomTransitionsEnabled(false);
      setAdvancedOpen(false);
      setSelectedTransitionIndex(0);
      setWorkspace(next);
      setSelectedId(next.keyframes[0].id);
      setPlaybackTime(0);
      setPlaying(false);
      setConfirmStationary(false);
      setConfirmClear(false);
      setConfirmObserved(false);
      setConfirmSensorDifferences(false);
      setTestGestureRepeat(false);
      setObservationNotes('');
      setMessage(`Deleted "${savedWorkspace.name}" from your Action library.`);
    } catch (error) {
      setMessage(error.message || 'Could not delete this arm action.');
    } finally {
      setBusy(false);
    }
  };

  const testTrajectory = async () => {
    if (previewSafetyOverride) {
      setMessage('Robot execution is blocked while the preview-only safety override is enabled.');
      return;
    }
    if (!isWorkspaceSaved) {
      setMessage('Save this draft to your Action library before physical testing.');
      return;
    }
    if (hasUnsavedChanges) {
      setMessage('Save your changes before physical testing.');
      return;
    }
    if (workspaceSafetyError) {
      setMessage(`This action cannot be tested until it passes safety checks: ${workspaceSafetyError}`);
      return;
    }
    if (!canTest) return;
    let testTargets;
    const includeGestureRepeat = testGestureRepeat && workspace.motion_type === 'gesture';
    try {
      testTargets = createRobotTrajectoryTargets(workspace, {
        includeGestureRepeat,
      }).targets;
    } catch (error) {
      setMessage(`This trajectory cannot be tested: ${error.message}`);
      return;
    }
    setBusy(true);
    setMessage('');
    setConfirmSensorDifferences(false);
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
          targets_rad: testTargets.map((target) => target.target_rad),
          ...(testTargets.every((target) => Number.isFinite(target.waist_yaw_rad))
            ? {
              waist_yaw_rad_by_target: testTargets.map(
                (target) => target.waist_yaw_rad,
              ),
            }
            : {}),
          transition_seconds: testTargets.map((target) => target.transition_seconds),
          hold_seconds_by_target: testTargets.map((target) => target.hold_seconds),
          include_gesture_repeat: includeGestureRepeat,
          candidate_id: workspace.id,
          catalog_id: workspace.source_recording?.id || null,
          workspace,
          hold_seconds: 0,
          confirm_robot_stationary: confirmStationary,
          confirm_arm_area_clear: confirmClear,
        }),
      });
      setWorkspace(result.workspace || workspace);
      setConfirmObserved(false);
      setConfirmSensorDifferences(false);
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
          accept_sensor_accuracy_differences: confirmSensorDifferences,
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
    if (!isWorkspaceSaved) {
      setMessage('Save this draft to your Action library before creating a backup.');
      return;
    }
    if (hasUnsavedChanges) {
      setMessage('Save your changes before creating a backup.');
      return;
    }
    if (!workspaceCanBeSaved) {
      setMessage(workspace.name.trim()
        ? `Save/export is unavailable until this draft passes safety checks: ${workspaceSafetyError}`
        : 'Name this action before exporting a backup.');
      return;
    }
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
      setMessage(`Created a backup of ${exported.workspaces.length} saved draft${exported.workspaces.length === 1 ? '' : 's'}.`);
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

  const restoreWorkspaceBackup = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    if (!confirmDiscardDraftChanges()) {
      event.target.value = '';
      return;
    }
    workspaceSelectionRevisionRef.current += 1;
    setBusy(true);
    setMessage('');
    try {
      const parsed = JSON.parse(await file.text());
      if (parsed.format === 'uni-edu-studio/g1-motion-recordings') {
        throw new Error('Recording collections are not action backups. Use Create 26 custom actions to build and save the reviewed motions.');
      }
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
      setCustomTransitionsEnabled(!usesDemoTiming(imported));
      setPlaying(false);
      setSavedWorkspaces((current) => [
        ...current.filter((item) => !importedWorkspaces.some((entry) => entry.id === item.id)),
        ...importedWorkspaces,
      ].sort((a, b) => a.name.localeCompare(b.name)));
      setSelectedId(imported.editor?.selected_keyframe_id || imported.keyframes[0].id);
      setPlaybackTime(imported.editor?.playback_time_seconds || 0);
      setConfirmStationary(false);
      setConfirmClear(false);
      setPreviewSafetyOverride(false);
      setConfirmObserved(false);
      setConfirmSensorDifferences(false);
      setTestGestureRepeat(false);
      setObservationNotes('');
      result.motions?.forEach((motion) => onMotionPublished?.(motion, null));
      setMessage(
        `Restored ${result.workspaces.length} saved draft${result.workspaces.length === 1 ? '' : 's'} from backup.`,
      );
    } catch (error) {
      setMessage(error.message || 'The selected arm workspace file is invalid.');
    } finally {
      event.target.value = '';
      setBusy(false);
    }
  };

  const dragJoint = (jointName, delta) => {
    if (jointName === 'waist_yaw_joint') {
      setPlaying(false);
      const keyframeTime = [...previewFrames].reverse()
        .find((frame) => frame.keyframe_id === selectedFrame.id)?.time;
      if (Number.isFinite(keyframeTime)) setPlaybackTime(keyframeTime);
      changePoseWaistYaw((selectedFrame.waist_yaw_rad ?? 0) + delta);
      return;
    }
    const index = G1_ARM_JOINT_NAMES.indexOf(jointName);
    if (index < 0) return;
    setPlaying(false);
    const keyframeTime = [...previewFrames].reverse()
      .find((frame) => frame.keyframe_id === selectedFrame.id)?.time;
    if (Number.isFinite(keyframeTime)) setPlaybackTime(keyframeTime);
    updateMotionWorkspace((current) => {
      const frames = current.keyframes.map((frame) => {
        if (frame.id !== selectedId) return frame;
        const target = frame.target_rad.map((position, jointIndex) => (
          jointIndex === index
            ? clampG1ArmJointPosition(index, position + delta)
            : position
        ));
        if (!previewSafetyOverride && !isG1ArmTargetCollisionFree(target, frame.waist_yaw_rad ?? 0)) return frame;
        return { ...frame, target_rad: target };
      });
      return {
        ...current,
        ...ensureSafeTiming(
          frames,
          current.transitions,
          current.ending,
          current.return_transition_seconds,
          current.keyframes,
          current.trajectory_profile,
          current.return_samples,
        ),
      };
    }, setMessage);
  };

  const selectKeyframe = (frame) => {
    setSelectedId(frame.id);
    const frameIndex = workspace.keyframes.findIndex((keyframe) => keyframe.id === frame.id);
    const time = timeline.keyframes[frameIndex].arrival_time_seconds;
    setPlaying(false);
    setPlaybackTime(time);
    setWorkspace((current) => ({
      ...current,
      editor: { ...current.editor, selected_keyframe_id: frame.id, playback_time_seconds: time, is_playing: false },
    }));
  };

  const startNewAction = () => {
    if (!confirmDiscardDraftChanges()) return;
    workspaceSelectionRevisionRef.current += 1;
    const next = createDemoWorkspace('');
    setWorkspace(next);
    setSelectedId(next.keyframes[0].id);
    setPlaybackTime(0);
    setPlaying(false);
    setCustomTransitionsEnabled(false);
    setAdvancedOpen(false);
    setSelectedTransitionIndex(0);
    setConfirmStationary(false);
    setConfirmClear(false);
    setPreviewSafetyOverride(false);
    setConfirmObserved(false);
    setConfirmSensorDifferences(false);
    setTestGestureRepeat(false);
    setObservationNotes('');
    setMessage('New pose action ready. Name it, edit the pose, then save.');
  };

  if (fullPage) {
    return (
      <div
        data-testid="arm-motion-planner-viewport"
        className="fixed inset-0 z-[120] flex flex-col overflow-hidden bg-[#101817]"
      >
        <main
          data-testid="arm-motion-planner-page"
          className="arm-motion-planner arm-motion-planner-full-page flex min-h-0 flex-1 flex-col overflow-hidden"
          aria-label="G1 upper-body motion planner"
        >
          {!previewExpanded && (
            <header className="flex shrink-0 flex-wrap items-center gap-3 border-b border-white/10 bg-[#182321] px-4 py-2.5">
              <button
                type="button"
                onClick={onClose}
                aria-label="Return to teacher workspace"
                className="grid size-9 shrink-0 place-items-center rounded border border-white/15 text-slate-200 hover:bg-white/10"
              >
                <X size={17} />
              </button>
              <div className="min-w-40 flex-1">
                <label htmlFor="arm-motion-name" className="sr-only">Action name</label>
                <input
                  id="arm-motion-name"
                  value={workspace.name}
                  onChange={(event) => updateMotionWorkspace((current) => ({
                    ...current,
                    name: event.target.value.slice(0, 120),
                  }), setMessage)}
                  placeholder="Name this action"
                  className="w-full bg-transparent text-base font-bold text-white outline-none placeholder:text-slate-500"
                />
                <p className="text-[10px] text-slate-400">
                  {workspace.keyframes.length === 1 ? 'Pose' : 'Gesture'}
                  {' · '}
                  {workspace.keyframes.length}/{ARM_MAX_KEYFRAMES} poses
                  {' · '}
                  {hasUnsavedChanges ? 'Unsaved changes' : isWorkspaceSaved ? 'Saved action' : 'New action'}
                  {' · '}
                  {customTransitionsEnabled ? 'Custom timing' : 'Demo timing'}
                  {sourceRecording && ` · Derived from ${sourceRecording.label}`}
                </p>
              </div>
              <label className="min-w-36 flex-1 text-[10px] text-slate-400 sm:max-w-64">
                Saved actions
                <select
                  aria-label="Saved actions"
                  value={isWorkspaceSaved ? workspace.id : 'unsaved'}
                  disabled={busy}
                  onChange={(event) => {
                    const next = savedWorkspaces.find((item) => item.id === event.target.value);
                    if (!next || !confirmDiscardDraftChanges()) return;
                    workspaceSelectionRevisionRef.current += 1;
                    const normalized = normalizeArmMotionWorkspace(next);
                    try {
                      validateArmMotionWorkspace(normalized);
                      setWorkspace(normalized);
                      setCustomTransitionsEnabled(!usesDemoTiming(normalized));
                      setSelectedId(normalized.editor?.selected_keyframe_id || normalized.keyframes[0].id);
                      setSelectedTransitionIndex(0);
                      setPlaybackTime(normalized.editor?.playback_time_seconds || 0);
                      setPlaying(false);
                      setConfirmStationary(false);
                      setConfirmClear(false);
                      setPreviewSafetyOverride(false);
                      setConfirmObserved(false);
                      setConfirmSensorDifferences(false);
                      setMessage(`Loaded "${normalized.name}".`);
                    } catch (error) {
                      setMessage(`This saved action cannot be loaded safely: ${error.message}`);
                    }
                  }}
                  className="mt-1 w-full rounded border border-white/15 bg-[#101817] px-2 py-1.5 text-xs text-white"
                >
                  <option value="unsaved">New action · {workspace.name || 'Untitled'}</option>
                  {savedWorkspaces.map((item) => (
                    <option key={item.id} value={item.id}>{item.name} · {item.motion_type}</option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                onClick={startNewAction}
                disabled={busy}
                className="rounded border border-white/15 px-3 py-2 text-xs font-semibold text-slate-100 hover:bg-white/10 disabled:opacity-40"
              >
                New
              </button>
              <button
                type="button"
                onClick={persist}
                disabled={busy || !workspaceCanBeSaved}
                title={workspaceSafetyError || (!workspace.name.trim() ? 'Name this action before saving.' : undefined)}
                className="inline-flex items-center gap-1.5 rounded bg-[#c6e86b] px-3 py-2 text-xs font-bold text-[#17211a] disabled:cursor-not-allowed disabled:opacity-40"
              >
                <Save size={14} /> {busy ? 'Saving…' : 'Save action'}
              </button>
              <button
                type="button"
                onClick={() => setAdvancedOpen((value) => !value)}
                aria-expanded={advancedOpen}
                aria-controls="arm-action-advanced-settings"
                className={`rounded border px-3 py-2 text-xs font-semibold ${
                  advancedOpen ? 'border-[#c6e86b]/60 bg-[#c6e86b]/10 text-[#d9f59a]' : 'border-white/15 text-slate-200 hover:bg-white/10'
                }`}
              >
                {advancedOpen ? 'Hide advanced' : 'Advanced settings'}
              </button>
            </header>
          )}

          {!previewExpanded && (
            <section
              aria-label="Motion storyboard"
              role="region"
              className="shrink-0 border-b border-white/10 bg-[#141f1c] px-3 py-2"
            >
              <div className="flex min-w-0 items-center gap-2 overflow-x-auto pb-1">
                <span className="sticky left-0 z-[1] shrink-0 bg-[#141f1c] pr-1 text-[10px] font-bold uppercase tracking-wide text-slate-400">
                  Sequence
                </span>
                {workspace.keyframes.map((frame, index) => {
                  const diagnostic = safetyDiagnostics[index];
                  const warning = Boolean(describeFrameDiagnostics(diagnostic));
                  const transition = workspace.transitions[index];
                  const from = index === 0
                    ? DEFAULT_ARM_POSE_RAD
                    : workspace.keyframes[index - 1].target_rad;
                  const fromWaist = index === 0
                    ? 0
                    : workspace.keyframes[index - 1].waist_yaw_rad ?? 0;
                  const speed = transitionSpeedForDuration(
                    from,
                    frame.target_rad,
                    transition.duration_seconds,
                    workspace.trajectory_profile,
                    fromWaist,
                    frame.waist_yaw_rad ?? 0,
                  );
                  const selected = selectedTransitionIndex === index;
                  return (
                    <Fragment key={frame.id}>
                      <button
                        type="button"
                        onClick={() => selectKeyframe(frame)}
                        aria-pressed={frame.id === selectedId}
                        className={`min-w-24 shrink-0 rounded-lg border px-3 py-2 text-left ${
                          warning
                            ? 'border-amber-400/70 bg-amber-400/10'
                            : frame.id === selectedId
                              ? 'border-[#c6e86b] bg-[#c6e86b]/10'
                              : 'border-white/10 bg-[#182321] hover:bg-white/10'
                        }`}
                      >
                        <span className="block text-xs font-bold text-white">
                          Pose {index + 1}{warning ? ' · Check' : ''}
                        </span>
                        <span className="mt-0.5 block text-[10px] text-slate-400">
                          Hold {frame.hold_seconds.toFixed(1)}s
                        </span>
                      </button>
                      {advancedOpen && (
                        <button
                          type="button"
                          onClick={() => setSelectedTransitionIndex(index)}
                          aria-label={`Transition from ${index === 0 ? 'rest' : `pose ${index}`} to pose ${index + 1}, ${transition.duration_seconds.toFixed(3)} seconds`}
                          aria-pressed={selected}
                          data-testid={`transition-segment-${index}`}
                          title={`Move ${transition.duration_seconds.toFixed(3)}s · ${speed.toFixed(2)} rad/s`}
                          style={{
                            flex: `0 0 ${Math.max(64, Math.min(280, transition.duration_seconds * 160))}px`,
                          }}
                          className={`flex min-w-16 flex-col items-center justify-center rounded-md border px-2 py-1.5 text-center ${
                            selected
                              ? 'border-[#c6e86b]/70 bg-[#c6e86b]/10 text-[#d9f59a]'
                              : diagnostic.transitionCollisionJointIndexes.length
                                ? 'border-amber-400/50 bg-amber-400/10 text-amber-200'
                                : 'border-white/10 bg-[#101817] text-slate-300 hover:bg-white/5'
                          }`}
                        >
                          <span className="text-[9px] uppercase tracking-wide">Move</span>
                          <span className="font-mono text-[11px] font-semibold">
                            {transition.duration_seconds.toFixed(3)}s
                          </span>
                        </button>
                      )}
                    </Fragment>
                  );
                })}
                <button
                  type="button"
                  onClick={() => addFrame(false)}
                  disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES || busy}
                  className="flex h-10 shrink-0 items-center gap-1 rounded-lg border border-dashed border-white/25 px-3 text-xs font-semibold text-slate-200 hover:bg-white/5 disabled:opacity-40"
                >
                  <Plus size={14} /> Add pose
                </button>
                <button
                  type="button"
                  onClick={() => addFrame(true)}
                  disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES || busy}
                  className="flex h-10 shrink-0 items-center gap-1 rounded-lg border border-white/10 px-3 text-xs text-slate-300 hover:bg-white/5 disabled:opacity-40"
                >
                  <Copy size={13} /> Duplicate
                </button>
                <button
                  type="button"
                  onClick={removeFrame}
                  disabled={workspace.keyframes.length <= 1 || busy}
                  className="flex h-10 shrink-0 items-center gap-1 rounded-lg border border-rose-400/30 px-3 text-xs text-rose-200 hover:bg-rose-400/10 disabled:opacity-40"
                >
                  <Trash2 size={13} /> Delete
                </button>
              </div>
              {workspace.keyframes.length === 1 && (
                <p className="pl-20 text-[10px] text-slate-500">
                  One pose is a Pose action. Add another pose to make a Gesture.
                </p>
              )}
            </section>
          )}

          <div className={`grid min-h-0 flex-1 grid-cols-1 overflow-y-auto lg:overflow-hidden ${
            previewExpanded ? 'lg:grid-cols-1' : 'lg:grid-cols-[minmax(0,1fr)_minmax(310px,390px)]'
          }`}>
            <section className="relative flex min-h-[300px] min-w-0 flex-col lg:min-h-0" aria-label="Live robot simulation">
              <div data-testid="arm-motion-preview-stage" className="relative min-h-0 flex-1 overflow-hidden bg-[radial-gradient(ellipse_at_55%_45%,rgba(159,190,154,0.18),transparent_58%),linear-gradient(145deg,#182321,#101817_58%,#1d2925)]">
                <ArmUpperBodyPreview3D
                  targets={currentPreviewFrame.joints_rad}
                  waistYaw={currentPreviewFrame.waist_yaw_rad ?? 0}
                  onJointChange={dragJoint}
                />
                <div className="absolute bottom-3 left-3 right-3 rounded-lg border border-white/10 bg-[#101817]/85 p-2.5 text-white backdrop-blur-sm">
                  <div className="flex items-center justify-between gap-2 text-[10px] text-slate-300">
                    <span>Preview only · {workspace.trajectory_profile === 'recorded_linear' ? 'Linear motion' : 'Smooth motion'}</span>
                    <span className="font-mono tabular-nums">{playbackTime.toFixed(1)} / {duration.toFixed(1)}s</span>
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
                    className="mt-1.5 w-full accent-[#c6e86b]"
                  />
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => {
                        if (playbackTime >= duration) setPlaybackTime(0);
                        setPlaying((current) => !current);
                      }}
                      className="inline-flex items-center gap-1 rounded bg-[#c6e86b] px-2.5 py-1 text-[11px] font-bold text-[#17211a]"
                    >
                      {playing ? <Pause size={13} /> : <Play size={13} />}
                      {playing ? 'Pause preview' : 'Play preview'}
                    </button>
                    <span className="text-[10px] text-slate-400">
                      Sample {previewFrames.indexOf(nearestPreviewFrame) + 1}/{previewFrames.length}
                    </span>
                    <button
                      type="button"
                      aria-label={previewExpanded ? 'Exit expanded preview' : 'Expand preview'}
                      onClick={() => setPreviewExpanded((value) => !value)}
                      className="ml-auto inline-flex items-center gap-1 rounded border border-white/20 px-2 py-1 text-[10px] text-slate-200 hover:bg-white/10"
                    >
                      {previewExpanded ? <Minimize2 size={12} /> : <Maximize2 size={12} />}
                      {previewExpanded ? 'Exit preview' : 'Expand preview'}
                    </button>
                  </div>
                </div>
              </div>
            </section>

            {!previewExpanded && (
              <aside className="flex min-h-0 flex-col overflow-y-auto border-t border-white/10 bg-[#182321] lg:border-l lg:border-t-0">
                <div className="sticky top-0 z-10 flex shrink-0 items-center justify-between gap-2 border-b border-white/10 bg-[#182321] px-4 py-3">
                  <div>
                    <h2 className="text-sm font-bold text-white">Pose {safeSelectedIndex + 1} controls</h2>
                    <p className="text-[10px] text-slate-400">Angles in radians · preview edits only</p>
                  </div>
                  <span className="text-[10px] text-slate-400">
                    {safeSelectedIndex + 1}/{workspace.keyframes.length}
                  </span>
                </div>
                <div className="space-y-4 p-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="mr-auto text-[10px] font-semibold uppercase tracking-wide text-slate-400">Mirror</span>
                    <button
                      type="button"
                      onClick={() => mirrorSelectedArm('left')}
                      aria-label={`Mirror left arm to right in pose ${safeSelectedIndex + 1}`}
                      className="rounded border border-white/15 px-2 py-1 text-[10px] font-semibold text-slate-200 hover:bg-white/10"
                    >
                      L → R
                    </button>
                    <button
                      type="button"
                      onClick={() => mirrorSelectedArm('right')}
                      aria-label={`Mirror right arm to left in pose ${safeSelectedIndex + 1}`}
                      className="rounded border border-white/15 px-2 py-1 text-[10px] font-semibold text-slate-200 hover:bg-white/10"
                    >
                      R → L
                    </button>
                    <button
                      type="button"
                      onClick={mirrorSelectedPose}
                      aria-label={`Mirror both arms in pose ${safeSelectedIndex + 1}`}
                      className="rounded border border-white/15 px-2 py-1 text-[10px] font-semibold text-slate-200 hover:bg-white/10"
                    >
                      Mirror both
                    </button>
                  </div>

                  <div className="flex items-center justify-between gap-2">
                    <div role="group" aria-label="Arm side" className="inline-flex rounded-md border border-white/10 bg-[#101817] p-0.5">
                      {['left', 'right'].map((side) => (
                        <button
                          key={side}
                          type="button"
                          aria-pressed={activeArmSide === side}
                          onClick={() => setActiveArmSide(side)}
                          className={`rounded px-3 py-1 text-xs font-semibold capitalize ${
                            activeArmSide === side ? 'bg-[#c6e86b] text-[#17211a]' : 'text-slate-300'
                          }`}
                        >
                          {side}
                        </button>
                      ))}
                    </div>
                    <span className="text-[10px] text-slate-500">Joint limits enforced</span>
                  </div>

                  <div className="space-y-3">
                    {activeArmJointIndexes.map((jointIndex) => {
                      const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
                      const value = selectedFrame.target_rad[jointIndex];
                      const warning = diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex])
                        .includes(jointIndex);
                      return (
                        <label key={G1_ARM_JOINT_NAMES[jointIndex]} className="block">
                          <span className="flex items-center justify-between gap-2 text-[11px] text-slate-300">
                            <span>{JOINT_LABELS[jointIndex]}</span>
                            <output className={`font-mono tabular-nums ${warning ? 'text-amber-300' : 'text-[#c6e86b]'}`}>
                              {value.toFixed(2)}
                            </output>
                          </span>
                          <input
                            type="range"
                            min={minimum}
                            max={maximum}
                            step="0.01"
                            value={value}
                            aria-label={`${JOINT_LABELS[jointIndex]} target in radians`}
                            aria-invalid={warning}
                            onChange={(event) => changePoseJoint(jointIndex, Number(event.target.value))}
                            className={`mt-1 w-full ${warning ? 'accent-amber-400' : 'accent-[#c6e86b]'}`}
                          />
                        </label>
                      );
                    })}
                    <label className="block border-t border-white/10 pt-3">
                      <span className="flex items-center justify-between gap-2 text-[11px] text-slate-300">
                        <span>Waist yaw</span>
                        <output className="font-mono tabular-nums text-[#c6e86b]">
                          {(selectedFrame.waist_yaw_rad ?? 0).toFixed(2)}
                        </output>
                      </span>
                      <input
                        type="range"
                        min={G1_WAIST_YAW_LIMITS[0]}
                        max={G1_WAIST_YAW_LIMITS[1]}
                        step="0.01"
                        value={selectedFrame.waist_yaw_rad ?? 0}
                        aria-label="Waist yaw target in radians"
                        onChange={(event) => changePoseWaistYaw(Number(event.target.value))}
                        className="mt-1 w-full accent-[#c6e86b]"
                      />
                    </label>
                  </div>

                  {advancedOpen && (
                    <div id="arm-action-advanced-settings" className="space-y-3 border-t border-white/10 pt-3">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <h3 className="text-xs font-bold uppercase tracking-wide text-white">Advanced settings</h3>
                          <p className="text-[10px] text-slate-400">Transitions, checks, publishing, and backups</p>
                        </div>
                        <button
                          type="button"
                          onClick={() => setAdvancedOpen(false)}
                          aria-label="Close advanced settings"
                          className="rounded border border-white/15 px-2 py-1 text-[10px] text-slate-300 hover:bg-white/10"
                        >
                          Close
                        </button>
                      </div>

                      <section className="rounded-lg border border-white/10 bg-[#101817] p-3">
                        <div className="mb-2 flex items-center justify-between gap-2">
                          <div>
                            <h4 className="text-xs font-semibold text-white">Transition timing</h4>
                            <p className="text-[10px] text-slate-400">Default: {ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND} rad/s</p>
                          </div>
                          <button
                            type="button"
                            onClick={() => {
                              updateWorkspace(
                                setWorkspace,
                                (current) => applyDemoTiming(current),
                                setMessage,
                              );
                              setCustomTransitionsEnabled(false);
                              setMessage('Restored the live demo default transition timings.');
                            }}
                            disabled={busy}
                            className="rounded border border-white/15 px-2 py-1 text-[10px] text-slate-200 hover:bg-white/10 disabled:opacity-40"
                          >
                            Reset defaults
                          </button>
                        </div>
                        <label className="mb-3 block text-[10px] text-slate-300">
                          Motion profile
                          <select
                            aria-label="Advanced motion profile"
                            value={workspace.trajectory_profile}
                            onChange={(event) => {
                              const profile = event.target.value;
                              setCustomTransitionsEnabled(true);
                              updateMotionWorkspace((current) => ({
                                ...current,
                                trajectory_profile: profile,
                                ...ensureSafeTiming(
                                  current.keyframes,
                                  current.transitions,
                                  current.ending,
                                  current.return_transition_seconds,
                                  current.keyframes,
                                  profile,
                                  current.return_samples,
                                ),
                              }), setMessage);
                            }}
                            className="mt-1 w-full rounded border border-white/15 bg-[#182321] px-2 py-1.5 text-xs text-white"
                          >
                            <option value="recorded_linear">Linear · live demo default</option>
                            <option value="smoothstep">Smooth start and stop</option>
                          </select>
                        </label>
                        <div className="space-y-2">
                          {workspace.transitions.map((transition, index) => {
                            const frame = workspace.keyframes[index];
                            const from = index === 0
                              ? DEFAULT_ARM_POSE_RAD
                              : workspace.keyframes[index - 1].target_rad;
                            const fromWaist = index === 0
                              ? 0
                              : workspace.keyframes[index - 1].waist_yaw_rad ?? 0;
                            const toWaist = frame.waist_yaw_rad ?? 0;
                            const peakSpeed = transitionSpeedForDuration(
                              from,
                              frame.target_rad,
                              transition.duration_seconds,
                              workspace.trajectory_profile,
                              fromWaist,
                              toWaist,
                            );
                            return (
                              <div
                                key={transition.id}
                                className={`rounded-md border p-2 ${
                                  selectedTransitionIndex === index
                                    ? 'border-[#c6e86b]/60 bg-[#c6e86b]/5'
                                    : 'border-white/10'
                                }`}
                              >
                                <button
                                  type="button"
                                  onClick={() => {
                                    setSelectedTransitionIndex(index);
                                    selectKeyframe(frame);
                                  }}
                                  className="mb-2 text-left text-[11px] font-semibold text-white"
                                >
                                  {index === 0 ? 'Rest' : `Pose ${index}`}
                                  {' → Pose '}
                                  {index + 1}
                                </button>
                                <div className="grid grid-cols-2 gap-2">
                                  <label className="text-[10px] text-slate-400">
                                    Move (seconds)
                                    <input
                                      type="number"
                                      min={minimumTransitionSeconds(from, frame.target_rad, workspace.trajectory_profile, fromWaist, toWaist)}
                                      max="3600"
                                      step="0.01"
                                      value={transition.duration_seconds}
                                      aria-label={`Transition to pose ${index + 1} duration in seconds`}
                                      onChange={(event) => updateTransition(index, Number(event.target.value))}
                                      className="mt-1 w-full rounded border border-white/15 bg-[#182321] px-2 py-1.5 text-xs text-white"
                                    />
                                  </label>
                                  <label className="text-[10px] text-slate-400">
                                    Peak speed (rad/s)
                                    <input
                                      type="number"
                                      min="0.01"
                                      max={ARM_MAX_JOINT_SPEED_RAD_PER_SECOND}
                                      step="0.01"
                                      value={Number(peakSpeed.toFixed(2))}
                                      aria-label={`Transition to pose ${index + 1} peak joint speed in radians per second`}
                                      onChange={(event) => updateTransitionSpeed(index, Number(event.target.value))}
                                      className="mt-1 w-full rounded border border-white/15 bg-[#182321] px-2 py-1.5 text-xs text-white"
                                    />
                                  </label>
                                </div>
                              </div>
                            );
                          })}
                          <div className="rounded-md border border-violet-300/20 p-2">
                            <p className="mb-2 text-[11px] font-semibold text-white">Return to relaxed pose</p>
                            <div className="grid grid-cols-2 gap-2">
                              <label className="text-[10px] text-slate-400">
                                Return (seconds)
                                <input
                                  type="number"
                                  min={minimumTransitionSeconds(returnFromTarget, DEFAULT_ARM_POSE_RAD, workspace.trajectory_profile, returnWaistYaw, 0)}
                                  max="3600"
                                  step="0.01"
                                  value={workspace.return_transition_seconds}
                                  aria-label="Return to relaxed default duration in seconds"
                                  onChange={(event) => updateReturnTransition(Number(event.target.value))}
                                  className="mt-1 w-full rounded border border-white/15 bg-[#182321] px-2 py-1.5 text-xs text-white"
                                />
                              </label>
                              <label className="text-[10px] text-slate-400">
                                Return speed (rad/s)
                                <input
                                  type="number"
                                  min="0.01"
                                  max={ARM_MAX_JOINT_SPEED_RAD_PER_SECOND}
                                  step="0.01"
                                  value={Number(returnTransitionSpeed.toFixed(2))}
                                  aria-label="Return to relaxed default peak joint speed in radians per second"
                                  onChange={(event) => updateReturnTransitionSpeed(Number(event.target.value))}
                                  className="mt-1 w-full rounded border border-white/15 bg-[#182321] px-2 py-1.5 text-xs text-white"
                                />
                              </label>
                            </div>
                            <label className="mt-2 block text-[10px] text-slate-300">
                              Final pose hold (seconds)
                              <input
                                type="number"
                                min="0"
                                max="3600"
                                step="0.1"
                                value={selectedFrame.hold_seconds}
                                aria-label="Hold final pose before release (seconds)"
                                onChange={(event) => updateFrame('hold_seconds', Number(event.target.value))}
                                className="mt-1 w-full rounded border border-white/15 bg-[#182321] px-2 py-1.5 text-xs text-white"
                              />
                            </label>
                          </div>
                        </div>
                        {workspace.motion_type === 'gesture' && (
                          <label className="mt-3 flex items-start gap-2 text-[10px] text-slate-300">
                            <input
                              type="checkbox"
                              checked={testGestureRepeat}
                              onChange={(event) => setTestGestureRepeat(event.target.checked)}
                              disabled={busy}
                            />
                            Include a last-to-first gesture repeat in the supervised physical test.
                          </label>
                        )}
                      </section>

                      <details open className="rounded-lg border border-white/10 bg-[#101817] p-3">
                        <summary className="cursor-pointer text-xs font-semibold text-white">Safety checks and troubleshooting</summary>
                        <div className="mt-2 space-y-2 text-[10px] leading-4 text-slate-300">
                          <p>Every pose, transition, gesture repeat, and return is checked before save, test, or publish.</p>
                          {workspaceSafetyError ? (
                            <p role="alert" className="rounded border border-rose-400/30 bg-rose-400/10 p-2 text-rose-200">
                              Action blocked: {workspaceSafetyError}
                            </p>
                          ) : (
                            <p className="rounded border border-emerald-400/25 bg-emerald-400/10 p-2 text-emerald-200">
                              Safety checks pass for this sequence.
                            </p>
                          )}
                          {safetyDiagnostics.map((diagnostic, index) => {
                            const detail = describeFrameDiagnostics(diagnostic);
                            return detail ? (
                              <p key={workspace.keyframes[index].id} className="rounded border border-amber-400/25 bg-amber-400/10 p-2 text-amber-100">
                                Pose {index + 1}: {detail}
                              </p>
                            ) : null;
                          })}
                          {!connected && <p className="text-amber-200">Robot test unavailable: connect the Legacy G1 SDK.</p>}
                          {blocked && <p className="text-amber-200">Robot test unavailable: another robot operation is active.</p>}
                          {message && <p role="status" className="rounded border border-white/10 p-2">{message}</p>}
                        </div>
                      </details>

                      <section className="rounded-lg border border-cyan-300/25 bg-cyan-300/5 p-3">
                        <h4 className="text-xs font-bold text-white">Publish to student Blocks &amp; scripts</h4>
                        <p className="mt-1 text-[10px] leading-4 text-slate-300">
                          After physical review and approval, publish this action for use in the regular Blocks/IDE workflow. Publishing does not run the robot.
                        </p>
                        <button
                          type="button"
                          onClick={publishTrajectory}
                          disabled={busy || !workspace.lifecycle?.approved || Boolean(workspace.lifecycle?.published_command)}
                          className="mt-3 w-full rounded bg-cyan-300 px-3 py-2 text-xs font-bold text-cyan-950 disabled:opacity-40"
                        >
                          {workspace.lifecycle?.published_command ? 'Published to Blocks/IDE' : 'Publish approved action'}
                        </button>
                        {!workspace.lifecycle?.approved && (
                          <p className="mt-2 text-[10px] text-slate-400">Complete a supervised test and teacher approval before publishing.</p>
                        )}
                      </section>

                      <details className="rounded-lg border border-white/10 bg-[#101817] p-3">
                        <summary className="cursor-pointer text-xs font-semibold text-white">Back up or restore actions</summary>
                        <div className="mt-2 flex flex-wrap gap-2">
                          <button type="button" onClick={() => exportWorkspaces(false)} disabled={busy || !isWorkspaceSaved || hasUnsavedChanges || !workspaceCanBeSaved} className="rounded border border-white/15 px-2 py-1.5 text-[10px] text-white disabled:opacity-40">
                            <Download size={12} className="mr-1 inline" /> Back up this action
                          </button>
                          <button type="button" onClick={() => exportWorkspaces(true)} disabled={busy || !isWorkspaceSaved || hasUnsavedChanges || !workspaceCanBeSaved} className="rounded border border-white/15 px-2 py-1.5 text-[10px] text-white disabled:opacity-40">
                            <Download size={12} className="mr-1 inline" /> Back up all
                          </button>
                          <button type="button" onClick={() => backupInputRef.current?.click()} disabled={busy} className="rounded border border-white/15 px-2 py-1.5 text-[10px] text-white disabled:opacity-40">
                            <Upload size={12} className="mr-1 inline" /> Restore backup
                          </button>
                          {isWorkspaceSaved && (
                            <button type="button" onClick={deleteSavedAction} disabled={busy} className="rounded border border-rose-300/30 px-2 py-1.5 text-[10px] text-rose-200 disabled:opacity-40">
                              Delete action
                            </button>
                          )}
                          <input ref={backupInputRef} type="file" accept="application/json,.json" onChange={restoreWorkspaceBackup} className="hidden" />
                        </div>
                      </details>
                    </div>
                  )}
                </div>
              </aside>
            )}
          </div>

          <footer className="shrink-0 border-t border-white/10 bg-[#182321] px-4 py-3">
            <div className="mx-auto max-w-6xl space-y-3">
              <div className="rounded border border-amber-300/30 bg-amber-300/5 p-2 text-[11px] leading-4 text-amber-100">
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
                  <div className="mt-2 border-t border-amber-300/20 pt-2" role="alert">
                    <p className="font-semibold">Clearance boundary crossed for local preview only; robot execution remains blocked.</p>
                    <ul className="mt-1 grid gap-1">
                      {safetyOverrideMessages.map((entry) => (
                        <li key={entry.key}>{entry.frame}: {entry.description}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
              <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
                <div className="grid gap-2 text-[11px] text-slate-300 sm:grid-cols-2">
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={confirmStationary}
                      onChange={(event) => setConfirmStationary(event.target.checked)}
                      disabled={busy}
                      className="mt-0.5 accent-[#c6e86b]"
                    />
                    <span>I confirm the robot is standing still.</span>
                  </label>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={confirmClear}
                      onChange={(event) => setConfirmClear(event.target.checked)}
                      disabled={busy}
                      className="mt-0.5 accent-[#c6e86b]"
                    />
                    <span>I confirm the full arm movement area is clear.</span>
                  </label>
                </div>
                <div className="min-w-0 flex-1 text-[11px]" role="status" aria-live="polite">
                  {workspaceSafetyError && (
                    <p className="text-rose-200">Safety check blocked: {workspaceSafetyError}</p>
                  )}
                  {previewSafetyOverride && (
                    <p className="text-amber-200">Robot execution remains disabled while preview-only override is enabled.</p>
                  )}
                  {!isWorkspaceSaved && <p className="text-amber-100">Save this action before running it on the robot.</p>}
                  {hasUnsavedChanges && isWorkspaceSaved && <p className="text-amber-100">Save changes before running the robot.</p>}
                  {!connected && <p className="text-amber-200">Connect the Legacy G1 SDK before running.</p>}
                  {connected && blocked && <p className="text-amber-200">Another robot operation is active.</p>}
                  {!workspaceSafetyError && !previewSafetyOverride && !message && connected && !blocked && !canTest && (
                    <p className="text-slate-400">Confirm both safety checks to enable robot execution.</p>
                  )}
                  {message && <p className="text-slate-300">{message}</p>}
                  {!message && !workspaceSafetyError && !hasUnsavedChanges && (
                    <p className="text-slate-500">Local preview is simulated. Robot execution requires a saved, safety-checked action.</p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={testTrajectory}
                  disabled={!canTest}
                  className="inline-flex shrink-0 items-center justify-center gap-2 rounded bg-emerald-500 px-4 py-2.5 text-xs font-bold text-emerald-950 hover:bg-emerald-400 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
                >
                  <Play size={14} /> {busy ? 'Running…' : 'Run on robot'}
                </button>
              </div>
              {workspace.lifecycle?.test_evidence && (
                <details className="rounded border border-white/10 p-2">
                  <summary className="cursor-pointer text-[10px] font-semibold text-white">
                    Test result: {workspace.lifecycle.test_status}
                  </summary>
                  <p className="mt-2 text-[10px] text-slate-300">
                    Sensor threshold: {Number(workspace.lifecycle.test_evidence.threshold_rad).toFixed(3)} rad p95.
                  </p>
                  <ul className="mt-1 space-y-1 text-[10px] text-slate-300">
                    {Object.entries(workspace.lifecycle.test_evidence.p95_error_rad_by_joint || {}).map(([jointName, error]) => (
                      <li key={jointName}>{jointDisplayName(jointName)}: {Number(error).toFixed(3)} rad p95</li>
                    ))}
                  </ul>
                  <button type="button" onClick={downloadTestEvidence} disabled={busy} className="mt-2 rounded border border-white/15 px-2 py-1 text-[10px] text-white">
                    Download detailed test evidence
                  </button>
                  <label className="mt-2 flex items-start gap-2 text-[10px] text-slate-200">
                    <input type="checkbox" checked={confirmObserved} onChange={(event) => setConfirmObserved(event.target.checked)} disabled={busy || workspace.lifecycle?.approved} />
                    I observed the full physical motion complete safely.
                  </label>
                  {workspace.lifecycle.test_status === 'failed' && (
                    <label className="mt-2 flex items-start gap-2 text-[10px] text-slate-200">
                      <input type="checkbox" checked={confirmSensorDifferences} onChange={(event) => setConfirmSensorDifferences(event.target.checked)} disabled={busy || workspace.lifecycle?.approved} />
                      I reviewed the sensor differences and accept based on direct observation.
                    </label>
                  )}
                  <label className="mt-2 block text-[10px] text-slate-300">
                    Observation notes (optional)
                    <textarea
                      maxLength={1000}
                      rows={2}
                      value={observationNotes}
                      onChange={(event) => setObservationNotes(event.target.value)}
                      disabled={busy || workspace.lifecycle?.approved}
                      className="mt-1 w-full rounded border border-white/15 bg-[#182321] p-2 text-xs text-white"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={approveTrajectory}
                    disabled={busy || workspace.lifecycle?.approved || !confirmObserved || (workspace.lifecycle.test_status === 'failed' && !confirmSensorDifferences)}
                    className="mt-2 rounded bg-emerald-400 px-3 py-1.5 text-[10px] font-bold text-emerald-950 disabled:opacity-40"
                  >
                    {workspace.lifecycle?.approved ? 'Approved' : 'Approve motion'}
                  </button>
                </details>
              )}
            </div>
          </footer>
        </main>
      </div>
    );
  }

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
          ? 'arm-motion-planner-full-page grid h-full min-h-0 w-full grid-cols-1 grid-rows-[auto_minmax(0,1fr)_auto] overflow-hidden bg-slate-50 lg:grid-cols-2 lg:grid-rows-[auto_minmax(0,1fr)_auto]'
          : 'flex h-[96dvh] w-full max-w-7xl flex-col overflow-hidden rounded-xl border border-slate-300 bg-slate-50 shadow-2xl'}`}
        role={fullPage ? undefined : 'dialog'}
        aria-modal={fullPage ? undefined : 'true'}
        aria-label="G1 upper-body motion planner"
        style={{ colorScheme: 'light' }}
      >
        <header className={`min-w-0 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 ${
          previewExpanded ? 'hidden' : ''
        } ${fullPage ? 'lg:col-start-2 lg:row-start-1' : ''}`}>
          <div className="min-w-0 flex-1">
            <label htmlFor="arm-motion-name" className="sr-only">Action name</label>
            <input
              id="arm-motion-name"
              value={workspace.name}
              onChange={(event) => updateWorkspace(setWorkspace, (current) => ({
                ...current,
                name: event.target.value.slice(0, 120),
              }), setMessage)}
              placeholder="Name this action"
              className="w-full truncate bg-transparent text-lg font-bold text-slate-900 outline-none"
            />
            <p id="arm-motion-planner-title" className="text-xs text-slate-600">
              {isWorkspaceSaved
                ? (hasUnsavedChanges ? 'Saved draft · unsaved changes; save to keep them.' : 'Saved draft')
                : 'Unsaved draft · save it to add it to your library.'}
              {sourceRecording && ` · Derived from: ${sourceRecording.label}`}
            </p>
          </div>
          <div className="flex shrink-0 rounded-md border border-slate-300 p-0.5" aria-label="Action type">
            {['pose', 'gesture'].map((motionType) => (
              <button
                key={motionType}
                type="button"
                aria-pressed={workspace.motion_type === motionType}
                onClick={() => selectMotionType(motionType)}
                className={`rounded px-2 py-1.5 text-xs font-semibold capitalize ${
                  workspace.motion_type === motionType
                    ? 'bg-cyan-800 text-white'
                    : 'text-slate-700 hover:bg-slate-100'
                }`}
              >
                {motionType}
              </button>
            ))}
          </div>
          <label className="min-w-32 text-xs text-slate-600 sm:min-w-48">
            Action library
            <select
              value={isWorkspaceSaved ? workspace.id : 'unsaved'}
              onChange={(event) => {
                const { value } = event.target;
                const next = savedWorkspaces.find((item) => item.id === value);
                if (!next) return;
                if (!confirmDiscardDraftChanges()) return;
                workspaceSelectionRevisionRef.current += 1;
                try {
                  const normalizedNext = normalizeArmMotionWorkspace(next);
                  validateArmMotionWorkspace(normalizedNext);
                  setWorkspace(normalizedNext);
                  setSelectedId(normalizedNext.editor?.selected_keyframe_id || normalizedNext.keyframes[0].id);
                  setPlaybackTime(normalizedNext.editor?.playback_time_seconds || 0);
                  setPlaying(false);
                  setConfirmStationary(false);
                  setConfirmClear(false);
                  setPreviewSafetyOverride(false);
                  setConfirmObserved(false);
                  setConfirmSensorDifferences(false);
                  setTestGestureRepeat(false);
                  setObservationNotes('');
                  setMessage(`Opened saved draft: ${normalizedNext.name}.`);
                } catch (error) {
                  setMessage(`This saved motion is unsafe to edit or play: ${error.message}`);
                }
              }}
              className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-900"
            >
              {!isWorkspaceSaved && (
                <option value="unsaved">Unsaved draft · {workspace.name || 'Name this action'}</option>
              )}
              <optgroup label="Saved drafts">
                {savedWorkspaces.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} · {item.motion_type}
                  </option>
                ))}
              </optgroup>
            </select>
          </label>
          <button
            type="button"
            onClick={() => {
              if (!confirmDiscardDraftChanges()) return;
              workspaceSelectionRevisionRef.current += 1;
              const next = createDemoWorkspace('');
              setCustomTransitionsEnabled(false);
              setWorkspace(next);
              setSelectedId(next.keyframes[0].id);
              setPlaybackTime(0);
              setPlaying(false);
              setConfirmStationary(false);
              setConfirmClear(false);
              setConfirmObserved(false);
              setConfirmSensorDifferences(false);
              setTestGestureRepeat(false);
              setObservationNotes('');
              setMessage('');
            }}
            className="rounded border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
          >
            New blank action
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

        <div
          className={`grid min-h-0 flex-1 grid-cols-1 ${
            previewExpanded
              ? 'grid-rows-[minmax(0,1fr)] overflow-hidden'
              : 'overflow-y-auto lg:grid-cols-[minmax(0,2fr)_minmax(360px,0.85fr)] lg:grid-rows-[minmax(0,1fr)_auto] lg:overflow-hidden'
          } ${fullPage ? 'lg:contents' : ''} ${
            previewExpanded && fullPage ? 'row-span-3' : ''
          }`}
        >
          <div
            data-testid="arm-motion-preview-stage"
            className={`relative bg-[radial-gradient(ellipse_at_50%_42%,#263a4d_0%,#111c2a_72%)] ${
              previewExpanded
                ? `min-h-0 ${fullPage ? 'lg:col-span-2 lg:row-span-3' : ''}`
                : `min-h-[44dvh] lg:col-start-1 lg:row-start-1 lg:min-h-0 ${
                  fullPage ? 'lg:row-span-2' : ''
                }`
            }`}
          >
            <ArmUpperBodyPreview3D
              targets={currentPreviewFrame.joints_rad}
              waistYaw={currentPreviewFrame.waist_yaw_rad ?? 0}
              onJointChange={dragJoint}
            />
            <div className="absolute bottom-3 left-3 right-3 rounded-xl border border-white/10 bg-slate-950/80 p-3 text-white shadow-xl backdrop-blur-sm">
              <div className="flex items-center justify-between gap-3 text-xs">
                <span>Preview · {workspace.preview_sample_hz} samples/sec · robot test fixed at {ARM_SDK_TARGET_RATE_HZ} Hz</span>
                <span data-testid="arm-motion-preview-time">
                  {playbackTime.toFixed(2)} / {duration.toFixed(2)} sec
                </span>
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
                  Sample {previewFrames.indexOf(nearestPreviewFrame) + 1} of {previewFrames.length}
                </span>
                <button
                  type="button"
                  aria-label={previewExpanded ? 'Exit expanded preview' : 'Expand preview'}
                  aria-pressed={previewExpanded}
                  onClick={() => setPreviewExpanded((expanded) => !expanded)}
                  className="inline-flex items-center gap-1 rounded border border-white/30 px-2 py-1 text-[11px] hover:bg-white/10"
                >
                  {previewExpanded ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                  <span className="hidden sm:inline">
                    {previewExpanded ? 'Exit expanded view' : 'Expand preview'}
                  </span>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    try {
                      const promoted = promoteArmMotionFrame(workspace, currentPreviewFrame);
                      validateArmMotionWorkspace(promoted);
                      setWorkspace(promoted);
                      setSelectedId(promoted.editor.selected_keyframe_id);
                      setMessage('Generated sample promoted to an editable keyframe.');
                    } catch (error) {
                      setMessage(error.message || 'That generated sample cannot be promoted safely.');
                    }
                  }}
                  disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES
                    || currentPreviewFrame.is_keyframe
                    || currentPreviewFrame.editable === false}
                  className="ml-auto rounded border border-cyan-300/50 px-2 py-1 text-[11px] disabled:opacity-40"
                >
                  Edit this generated sample
                </button>
              </div>
            </div>
          </div>

          <aside className={`flex min-h-0 flex-col gap-3 overflow-y-auto border-t border-slate-200 bg-white p-3 lg:col-start-2 ${
            fullPage ? 'lg:row-start-2' : 'lg:row-start-1'
          } lg:border-l lg:border-t-0 ${
            previewExpanded ? 'hidden' : ''
          }`}>
            <div className="sticky top-0 z-10 -mx-3 -mt-3 flex items-center justify-between gap-2 border-b border-slate-100 bg-white px-3 py-2">
              <h2 className="text-sm font-bold text-slate-900">Pose controls</h2>
              <span className="text-xs text-slate-500">Pose {safeSelectedIndex + 1} of {workspace.keyframes.length}</span>
            </div>
            <section className="rounded-lg border border-slate-200 bg-slate-50 p-2.5">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-xs font-semibold text-slate-800">Pose timing</h3>
                <span className="text-[11px] text-slate-600">
                  Arrives {timeline.keyframes[safeSelectedIndex].arrival_time_seconds.toFixed(2)}s · edit move time below
                </span>
              </div>
              <label className="mt-2 flex items-center justify-between gap-3 text-xs font-medium text-slate-700">
                <span>{safeSelectedIndex === workspace.keyframes.length - 1 ? 'Hold before return' : 'Hold duration'} (sec)</span>
                <input
                  type="text" inputMode="decimal" min="0" max="3600" step="0.1"
                  value={numericInputValue(`hold-${selectedFrame.id}`, selectedFrame.hold_seconds)}
                  onFocus={(event) => event.currentTarget.select()}
                  onChange={(event) => setNumericDraft(`hold-${selectedFrame.id}`, event.target.value)}
                  onBlur={() => commitNumericDraft(
                    `hold-${selectedFrame.id}`,
                    (value) => Math.min(3600, Math.max(0, value)),
                    (value) => updateFrame('hold_seconds', value),
                  )}
                  onKeyDown={(event) => handleNumericKeyDown(event, `hold-${selectedFrame.id}`)}
                  className="w-24 rounded border border-slate-300 bg-white px-2 py-1.5 text-right text-slate-900"
                />
              </label>
            </section>

            <section className="rounded-lg border border-slate-200 bg-white p-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-semibold text-slate-800">Arm joints</h3>
                  <p className="text-[10px] text-slate-500">Targets in radians</p>
                </div>
                <div role="group" aria-label="Arm side" className="inline-flex rounded-md bg-slate-100 p-0.5">
                  {['left', 'right'].map((side) => (
                    <button
                      key={side}
                      type="button"
                      aria-pressed={activeArmSide === side}
                      onClick={() => setActiveArmSide(side)}
                      className={`rounded px-2.5 py-1 text-xs font-semibold capitalize ${
                        activeArmSide === side
                          ? 'bg-white text-slate-900 shadow-sm'
                          : 'text-slate-500 hover:text-slate-800'
                      }`}
                    >
                      {side}
                    </button>
                  ))}
                </div>
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5 border-b border-slate-100 pb-2">
                <button
                  type="button"
                  onClick={() => mirrorSelectedArm('left')}
                  disabled={busy}
                  aria-label={`Mirror left arm to right in pose ${safeSelectedIndex + 1}`}
                  title="Copy left arm to right"
                  className="rounded border border-cyan-200 px-2 py-1 text-[10px] font-medium text-cyan-900 hover:bg-cyan-50 disabled:opacity-50"
                >
                  L → R
                </button>
                <button
                  type="button"
                  onClick={() => mirrorSelectedArm('right')}
                  disabled={busy}
                  aria-label={`Mirror right arm to left in pose ${safeSelectedIndex + 1}`}
                  title="Copy right arm to left"
                  className="rounded border border-cyan-200 px-2 py-1 text-[10px] font-medium text-cyan-900 hover:bg-cyan-50 disabled:opacity-50"
                >
                  R → L
                </button>
                <button
                  type="button"
                  onClick={mirrorSelectedPose}
                  disabled={busy}
                  aria-label={`Mirror both arms in pose ${safeSelectedIndex + 1}`}
                  title="Mirror both arms"
                  className="rounded border border-cyan-200 px-2 py-1 text-[10px] font-medium text-cyan-900 hover:bg-cyan-50 disabled:opacity-50"
                >
                  Mirror both
                </button>
              </div>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {activeArmJointIndexes.map((jointIndex) => {
                  const label = JOINT_LABELS[jointIndex];
                  const shortLabel = label.replace(/^(left|right)\s+/i, '');
                  const [minimum, maximum] = G1_ARM_JOINT_LIMITS[jointIndex];
                  const value = selectedFrame.target_rad[jointIndex];
                  const jointHasWarning = diagnosticJointIndexes(
                    safetyDiagnostics[safeSelectedIndex],
                  ).includes(jointIndex);
                  return (
                    <label
                      key={G1_ARM_JOINT_NAMES[jointIndex]}
                      className={`min-w-0 rounded-md border p-2 text-[11px] font-medium ${
                        jointHasWarning
                          ? 'border-amber-300 bg-amber-50 text-amber-900'
                          : 'border-slate-200 bg-slate-50 text-slate-700'
                      }`}
                    >
                      <span className="flex items-center justify-between gap-1">
                        <span className="truncate">{shortLabel}{jointHasWarning ? ' · check' : ''}</span>
                        <input
                          type="text" inputMode="decimal" min={minimum} max={maximum} step="0.01"
                          aria-label={`${label} value in radians`}
                          value={numericInputValue(
                            `joint-${selectedFrame.id}-${jointIndex}`,
                            value.toFixed(2),
                          )}
                          aria-invalid={jointHasWarning}
                          onFocus={(event) => event.currentTarget.select()}
                          onChange={(event) => setNumericDraft(
                            `joint-${selectedFrame.id}-${jointIndex}`,
                            event.target.value,
                          )}
                          onBlur={() => commitNumericDraft(
                            `joint-${selectedFrame.id}-${jointIndex}`,
                            (nextValue) => roundG1ArmJointPosition(jointIndex, nextValue),
                            (nextValue) => changePoseJoint(jointIndex, nextValue),
                          )}
                          onKeyDown={(event) => handleNumericKeyDown(
                            event,
                            `joint-${selectedFrame.id}-${jointIndex}`,
                          )}
                          className={`w-14 rounded border bg-white px-1 py-0.5 text-right text-slate-900 ${
                            jointHasWarning ? 'border-amber-500' : 'border-slate-300'
                          }`}
                        />
                      </span>
                      <input
                        type="range" min={minimum} max={maximum} step="0.01" value={value}
                        aria-label={`${label} target in radians`}
                        aria-invalid={jointHasWarning}
                        onChange={(event) => changePoseJoint(jointIndex, Number(event.target.value))}
                        className={`mt-1 w-full ${jointHasWarning ? 'accent-amber-700' : 'accent-cyan-700'}`}
                      />
                    </label>
                  );
                })}
              </div>
            </section>

            <section className={`rounded-lg border p-2.5 ${
              diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex]).includes(10)
                ? 'border-amber-300 bg-amber-50'
                : 'border-slate-200 bg-white'
            }`}>
              <label className={`block text-[11px] font-medium ${
                diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex]).includes(10)
                  ? 'text-amber-900'
                  : 'text-slate-700'
              }`}>
                <span className="flex items-center justify-between gap-2">
                  <span>Waist yaw{diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex]).includes(10) ? ' · check' : ''}</span>
                  <span className="text-[10px] font-normal text-slate-500">
                    Max {G1_WAIST_YAW_MAX_SPEED_RAD_PER_SECOND} rad/s
                  </span>
                  <input
                    type="text"
                    inputMode="decimal"
                    min={G1_WAIST_YAW_LIMITS[0]}
                    max={G1_WAIST_YAW_LIMITS[1]}
                    step="0.01"
                    aria-label="Waist yaw value in radians"
                    value={numericInputValue(
                      `waist-${selectedFrame.id}`,
                      (selectedFrame.waist_yaw_rad ?? 0).toFixed(2),
                    )}
                    aria-invalid={diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex]).includes(10)}
                    onFocus={(event) => event.currentTarget.select()}
                    onChange={(event) => setNumericDraft(`waist-${selectedFrame.id}`, event.target.value)}
                    onBlur={() => commitNumericDraft(
                      `waist-${selectedFrame.id}`,
                      (nextValue) => Math.max(
                        G1_WAIST_YAW_LIMITS[0],
                        Math.min(G1_WAIST_YAW_LIMITS[1], Math.round(nextValue * 100) / 100),
                      ),
                      changePoseWaistYaw,
                    )}
                    onKeyDown={(event) => handleNumericKeyDown(event, `waist-${selectedFrame.id}`)}
                    className="w-16 rounded border border-slate-300 bg-white px-1.5 py-0.5 text-right text-slate-900"
                  />
                </span>
                <input
                  type="range"
                  min={G1_WAIST_YAW_LIMITS[0]}
                  max={G1_WAIST_YAW_LIMITS[1]}
                  step="any"
                  value={selectedFrame.waist_yaw_rad ?? 0}
                  aria-label="Waist yaw target in radians"
                  aria-invalid={diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex]).includes(10)}
                  onChange={(event) => {
                    setPlaying(false);
                    changePoseWaistYaw(Number(event.target.value));
                  }}
                  className={`mt-1 w-full ${
                    diagnosticJointIndexes(safetyDiagnostics[safeSelectedIndex]).includes(10)
                      ? 'accent-amber-700'
                      : 'accent-cyan-700'
                  }`}
                />
              </label>
            </section>

            <details className="rounded-lg border border-slate-200 bg-white px-2.5 py-2">
              <summary className="cursor-pointer text-xs font-semibold text-slate-700">
                Preview settings &amp; playback
              </summary>
              <label className="mt-2 block text-xs font-medium text-slate-700">
                Preview sample density
                <select
                  value={workspace.preview_sample_hz}
                  onChange={(event) => updateWorkspace(setWorkspace, (current) => ({
                    ...current, preview_sample_hz: Number(event.target.value),
                  }), setMessage)}
                  className="mt-1 w-full rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-900"
                >
                  {ARM_PREVIEW_SAMPLE_RATES_HZ.map((rate) => <option key={rate} value={rate}>{rate} Hz</option>)}
                </select>
              </label>
              <p className="mt-2 rounded-md border border-sky-200 bg-sky-50 p-2 text-xs font-medium text-sky-950">
                Each pose holds for its configured time. The motion then returns to relaxed default and releases upper-body control.
              </p>
            </details>
          </aside>
          <section
            aria-label="Motion storyboard"
            className={`min-w-0 border-t border-slate-200 bg-slate-50 p-3 ${
              fullPage ? 'lg:col-start-1 lg:row-start-3' : 'lg:col-span-2 lg:row-start-2'
            } ${
              previewExpanded ? 'hidden' : ''
            }`}
          >
            <div className="flex flex-wrap items-center gap-1.5">
              <h2 className="mr-auto text-sm font-bold text-slate-900">Motion timeline</h2>
              <span className="mr-2 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-semibold text-slate-800">
                {workspace.motion_type === 'pose' ? 'Pose' : 'Gesture'} · {workspace.keyframes.length}/{ARM_MAX_KEYFRAMES} targets
              </span>
              <button type="button" onClick={() => addFrame(false)} disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES} className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"><Plus size={14} /> Add pose</button>
              <button type="button" onClick={() => addFrame(true)} disabled={workspace.keyframes.length >= ARM_MAX_KEYFRAMES} className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"><Copy size={13} /> Duplicate</button>
              <button type="button" onClick={() => moveFrame(-1)} disabled={safeSelectedIndex === 0} aria-label="Move pose earlier" className="rounded-md border border-slate-300 bg-white p-1.5 text-slate-800 hover:bg-slate-100 disabled:opacity-40"><ArrowUp size={14} /></button>
              <button type="button" onClick={() => moveFrame(1)} disabled={safeSelectedIndex === workspace.keyframes.length - 1} aria-label="Move pose later" className="rounded-md border border-slate-300 bg-white p-1.5 text-slate-800 hover:bg-slate-100 disabled:opacity-40"><ArrowDown size={14} /></button>
              <button type="button" onClick={removeFrame} disabled={workspace.keyframes.length <= 1} className="inline-flex items-center gap-1 rounded-md border border-rose-200 bg-white px-2.5 py-1.5 text-xs text-rose-700 hover:bg-rose-50 disabled:opacity-40"><Trash2 size={13} /> Delete</button>
            </div>
            <p className="mt-2 text-[11px] text-slate-600">
              Set movement time on each transition segment; set pauses on poses. New motions use smooth acceleration and deceleration; Legacy actions retain linear timing, rounded up to the 250 Hz control tick during physical playback.
              New transitions default to {ARM_DEFAULT_JOINT_SPEED_RAD_PER_SECOND} rad/s. You can set a different peak speed up to {ARM_MAX_JOINT_SPEED_RAD_PER_SECOND} rad/s.
            </p>
            <div className="mt-2 flex gap-2 overflow-x-auto pb-1">
              {workspace.keyframes.map((frame, index) => {
                const diagnostic = safetyDiagnostics[index];
                const diagnosticText = describeFrameDiagnostics(diagnostic);
                const hasFrameWarning = Boolean(diagnosticText);
                const fromTarget = index > 0
                  ? workspace.keyframes[index - 1].target_rad
                  : DEFAULT_ARM_POSE_RAD;
                const fromWaistYawRad = index > 0
                  ? workspace.keyframes[index - 1].waist_yaw_rad ?? 0
                  : 0;
                const toWaistYawRad = frame.waist_yaw_rad ?? 0;
                const maximumJointDelta = getMaximumJointDelta(
                  fromTarget,
                  frame.target_rad,
                  fromWaistYawRad,
                  toWaistYawRad,
                );
                const transitionSpeed = transitionSpeedForDuration(
                  fromTarget,
                  frame.target_rad,
                  workspace.transitions[index].duration_seconds,
                  workspace.trajectory_profile,
                  fromWaistYawRad,
                  toWaistYawRad,
                );
                return (
                  <Fragment key={frame.id}>
                  <div className={`min-w-56 rounded-lg border p-2 text-xs ${
                    diagnostic.transitionCollisionJointIndexes.length
                      ? 'border-amber-500 bg-amber-50 ring-1 ring-amber-300'
                      : 'border-cyan-200 bg-cyan-50'
                  }`}>
                    <span className="block font-semibold text-cyan-950">
                      {index === 0 ? 'Start' : `Pose ${index}`} → Pose {index + 1}
                    </span>
                    {diagnostic.transitionCollisionJointIndexes.length > 0 && (
                      <span className="mt-1 block text-[10px] font-semibold text-amber-900">
                        Incoming path warning · {diagnostic.transitionCollisionJointIndexes
                          .map((jointIndex) => JOINT_LABELS[jointIndex]).join(', ')}
                      </span>
                    )}
                    <div className="mt-1 grid grid-cols-2 gap-1">
                      <label className="block text-[10px] text-slate-700">
                        Move (seconds)
                        <input
                          type="text" inputMode="decimal" min={minimumTransitionSeconds(
                            fromTarget,
                            frame.target_rad,
                            workspace.trajectory_profile,
                            fromWaistYawRad,
                            toWaistYawRad,
                          )}
                          max="3600" step="0.01"
                          value={numericInputValue(
                            `duration-${workspace.transitions[index].id}`,
                            formatMinimumDuration(workspace.transitions[index].duration_seconds),
                          )}
                          onFocus={(event) => event.currentTarget.select()}
                          onChange={(event) => setNumericDraft(
                            `duration-${workspace.transitions[index].id}`,
                            event.target.value,
                          )}
                          onBlur={() => commitNumericDraft(
                            `duration-${workspace.transitions[index].id}`,
                            (value) => Math.min(
                              3600,
                              Math.max(
                                minimumTransitionSeconds(
                                  fromTarget,
                                  frame.target_rad,
                                  workspace.trajectory_profile,
                                  fromWaistYawRad,
                                  toWaistYawRad,
                                ),
                                value,
                              ),
                            ),
                            (value) => updateTransition(index, value),
                          )}
                          onKeyDown={(event) => handleNumericKeyDown(
                            event,
                            `duration-${workspace.transitions[index].id}`,
                          )}
                          aria-label={`Transition to pose ${index + 1} duration in seconds`}
                          className="mt-0.5 w-full rounded border border-cyan-200 bg-white px-2 py-1 text-slate-900"
                        />
                      </label>
                      <label className="block text-[10px] text-slate-700">
                        Peak rate (rad/s)
                        <input
                          type="text" inputMode="decimal"
                          min={maximumJointDelta > 0 ? Math.max(0.000001, maximumJointDelta / 3600) : 0}
                          max={ARM_MAX_JOINT_SPEED_RAD_PER_SECOND}
                          step="any"
                          value={numericInputValue(
                            `speed-${workspace.transitions[index].id}`,
                            transitionSpeed === 0 ? '0' : String(Number(transitionSpeed.toPrecision(4))),
                          )}
                          disabled={maximumJointDelta === 0}
                          onFocus={(event) => event.currentTarget.select()}
                          onChange={(event) => setNumericDraft(
                            `speed-${workspace.transitions[index].id}`,
                            event.target.value,
                          )}
                          onBlur={() => commitNumericDraft(
                            `speed-${workspace.transitions[index].id}`,
                            (speed) => Math.min(
                              ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
                              Math.max(
                                maximumJointDelta / 3600,
                                speed,
                              ),
                            ),
                            (speed) => updateTransitionSpeed(index, speed),
                          )}
                          onKeyDown={(event) => handleNumericKeyDown(
                            event,
                            `speed-${workspace.transitions[index].id}`,
                          )}
                          aria-label={`Transition to pose ${index + 1} peak joint speed in radians per second`}
                          className="mt-0.5 w-full rounded border border-cyan-200 bg-white px-2 py-1 text-slate-900 disabled:bg-slate-100"
                        />
                      </label>
                    </div>
                    <span className="mt-1 block text-[10px] text-slate-600">
                      Arrives {timeline.keyframes[index].arrival_time_seconds.toFixed(2)}s
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => selectKeyframe(frame)}
                    aria-pressed={frame.id === selectedId}
                    title={diagnosticText || undefined}
                    className={`min-w-36 rounded-lg border px-3 py-2 text-left text-xs shadow-sm transition-colors ${
                      hasFrameWarning
                        ? 'border-amber-500 bg-amber-50 ring-1 ring-amber-300'
                        : frame.id === selectedId
                          ? 'border-cyan-700 bg-cyan-50 ring-1 ring-cyan-700/20'
                          : 'border-slate-200 bg-white hover:border-slate-400'
                    }`}
                  >
                    <span className="block font-semibold text-slate-900">Pose {index + 1}</span>
                    <span className="mt-1 block text-[10px] text-slate-600">
                      Hold {frame.hold_seconds.toFixed(1)}s · {timeline.keyframes[index].arrival_time_seconds.toFixed(2)}s
                    </span>
                    {hasFrameWarning && (
                      <span className="mt-1 block text-[10px] font-semibold text-amber-900">
                        Warning · {diagnosticText}
                      </span>
                    )}
                  </button>
                  </Fragment>
                );
              })}
              <div className="min-w-56 rounded-lg border border-violet-200 bg-violet-50 p-2 text-xs">
                <span className="block font-semibold text-violet-950">
                  {workspace.return_samples?.length
                    ? 'Recorded release → relaxed default'
                    : `Pose ${workspace.keyframes.length} → relaxed default`}
                </span>
                {workspace.return_samples?.length > 0 && (
                  <span className="mt-1 block text-[10px] text-violet-800">
                    Captured path: {workspace.return_samples.length} release samples, then
                    {' '}{formatMinimumDuration(workspace.return_transition_seconds)}s final alignment.
                  </span>
                )}
                <div className="mt-1 grid grid-cols-2 gap-1">
                  <label className="block text-[10px] text-slate-700">
                    Return (seconds)
                    <input
                      type="text"
                      inputMode="decimal"
                      min={minimumTransitionSeconds(
                        returnFromTarget,
                        DEFAULT_ARM_POSE_RAD,
                        workspace.trajectory_profile,
                        returnWaistYaw,
                        0,
                      )}
                      max="3600"
                      step="0.01"
                      value={numericInputValue(
                        'return-duration',
                        formatMinimumDuration(workspace.return_transition_seconds),
                      )}
                      onFocus={(event) => event.currentTarget.select()}
                      onChange={(event) => setNumericDraft('return-duration', event.target.value)}
                      onBlur={() => commitNumericDraft(
                        'return-duration',
                        (value) => Math.min(
                          3600,
                          Math.max(
                            minimumTransitionSeconds(
                              returnFromTarget,
                              DEFAULT_ARM_POSE_RAD,
                              workspace.trajectory_profile,
                              returnWaistYaw,
                              0,
                            ),
                            value,
                          ),
                        ),
                        updateReturnTransition,
                      )}
                      onKeyDown={(event) => handleNumericKeyDown(event, 'return-duration')}
                      aria-label="Return to relaxed default duration in seconds"
                      className="mt-0.5 w-full rounded border border-violet-200 bg-white px-2 py-1 text-slate-900"
                    />
                  </label>
                  <label className="block text-[10px] text-slate-700">
                    Peak rate (rad/s)
                    <input
                      type="text"
                      inputMode="decimal"
                      min={returnJointDelta > 0 ? Math.max(Number.EPSILON, returnJointDelta / 3600) : 0}
                      max={ARM_MAX_JOINT_SPEED_RAD_PER_SECOND}
                      step="any"
                      disabled={returnJointDelta === 0}
                      value={numericInputValue(
                        'return-speed',
                        returnTransitionSpeed === 0
                          ? '0'
                          : String(Number(returnTransitionSpeed.toPrecision(4))),
                      )}
                      onFocus={(event) => event.currentTarget.select()}
                      onChange={(event) => setNumericDraft('return-speed', event.target.value)}
                      onBlur={() => commitNumericDraft(
                        'return-speed',
                        (speed) => Math.min(
                          ARM_MAX_JOINT_SPEED_RAD_PER_SECOND,
                          Math.max(returnJointDelta / 3600, speed),
                        ),
                        updateReturnTransitionSpeed,
                      )}
                      onKeyDown={(event) => handleNumericKeyDown(event, 'return-speed')}
                      aria-label="Return to relaxed default peak joint speed in radians per second"
                      className="mt-0.5 w-full rounded border border-violet-200 bg-white px-2 py-1 text-slate-900 disabled:bg-slate-100"
                    />
                  </label>
                </div>
                <span className="mt-1 block text-[10px] text-slate-600">
                  Return is included in the approved test and preview.
                </span>
              </div>
            </div>
          </section>
        </div>

        <footer className={`min-w-0 border-t border-slate-200 bg-white p-3 ${
          fullPage ? 'lg:col-start-2 lg:row-start-3' : ''
        } ${previewExpanded ? 'hidden' : ''}`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={persist} disabled={busy || !workspaceCanBeSaved} title={workspaceSafetyError || undefined} className="inline-flex items-center gap-1 rounded bg-slate-800 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"><Save size={14} /> Save draft</button>
              {isWorkspaceSaved && (
                <button
                  type="button"
                  onClick={deleteSavedAction}
                  disabled={busy}
                  className="inline-flex items-center gap-1 rounded border border-rose-300 bg-white px-3 py-2 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                >
                  <Trash2 size={14} /> Delete action
                </button>
              )}
              {isWorkspaceSaved && hasUnsavedChanges && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    if (!savedWorkspace) return;
                    const restored = normalizeArmMotionWorkspace(savedWorkspace);
                    setWorkspace(restored);
                    setSelectedId(restored.editor?.selected_keyframe_id || restored.keyframes[0].id);
                    setPlaybackTime(restored.editor?.playback_time_seconds || 0);
                    setPlaying(false);
                    setConfirmStationary(false);
                    setConfirmClear(false);
                    setConfirmObserved(false);
                    setConfirmSensorDifferences(false);
                    setTestGestureRepeat(false);
                    setObservationNotes('');
                    setMessage('Unsaved changes discarded; loaded the saved draft.');
                  }}
                  className="rounded border border-slate-300 px-3 py-2 text-xs disabled:opacity-50"
                >
                  Discard changes
                </button>
              )}
            </div>
            <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-medium text-slate-600">
              {hasUnsavedChanges
                ? 'Unsaved changes'
                : workspace.lifecycle?.approved
                  ? 'Teacher approved'
                  : workspace.lifecycle?.test_status === 'passed'
                    ? 'Test passed · approval required'
                    : workspace.lifecycle?.test_status === 'failed'
                      ? 'Physical test failed'
                      : 'Not physically tested'}
            </span>
          </div>
          <details className="mt-2 rounded-lg border border-slate-200 px-2.5 py-2">
            <summary className="cursor-pointer text-xs font-semibold text-slate-700">Backup and restore</summary>
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" onClick={() => exportWorkspaces(false)} disabled={busy || !workspaceCanBeSaved || !isWorkspaceSaved || hasUnsavedChanges} className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs disabled:opacity-50"><Download size={14} /> Backup this draft</button>
              <button
                type="button"
                onClick={() => exportWorkspaces(true)}
                disabled={busy || !workspaceCanBeSaved || !isWorkspaceSaved || hasUnsavedChanges}
                className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs disabled:opacity-50"
              >
                <Download size={14} /> Backup all drafts
              </button>
              {workspace.lifecycle?.test_evidence && (
                <button type="button" onClick={downloadTestEvidence} disabled={busy} className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs disabled:opacity-50">
                  <Download size={14} /> Test evidence
                </button>
              )}
              <button type="button" onClick={() => backupInputRef.current?.click()} disabled={busy} className="inline-flex items-center gap-1 rounded border px-3 py-2 text-xs"><Upload size={14} /> Restore backup</button>
              <input ref={backupInputRef} type="file" accept="application/json,.json" onChange={restoreWorkspaceBackup} className="hidden" />
            </div>
          </details>
          {!workspaceCanBeSaved && workspaceSafetyError && (
            <p role="status" className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-950">
              Safety checks failed; save and physical testing are disabled. {workspaceSafetyError}
            </p>
          )}
          {!workspace.name.trim() && (
            <p className="mt-2 text-xs text-slate-600">Name this action to enable <strong>Save draft</strong>.</p>
          )}
          {workspaceCanBeSaved && !isWorkspaceSaved && (
            <p className="mt-2 text-xs text-slate-600">Save this draft to your Action library before testing or creating a backup.</p>
          )}
          {hasUnsavedChanges && isWorkspaceSaved && (
            <p className="mt-2 text-xs text-slate-600">Save your changes before testing or creating a backup.</p>
          )}
          <section className="mt-2 rounded-lg border border-amber-200 bg-amber-50/40 p-2.5">
            <div className="mb-2 flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold text-slate-800">Physical test &amp; approval</h3>
              <span className="text-[10px] text-slate-600">Supervised robot only</span>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
            <label className="flex items-start gap-1.5 text-[11px] text-slate-700">
              <input type="checkbox" checked={confirmStationary} onChange={(event) => setConfirmStationary(event.target.checked)} disabled={busy} />
              Robot is upright and standing still.
            </label>
            <label className="flex items-start gap-1.5 text-[11px] text-slate-700">
              <input type="checkbox" checked={confirmClear} onChange={(event) => setConfirmClear(event.target.checked)} disabled={busy} />
              Arm area is clear; I am supervising.
            </label>
            </div>
            {workspace.motion_type === 'gesture' && (
              <label className="mt-2 flex items-start gap-1.5 text-[11px] text-slate-700">
                <input
                  type="checkbox"
                  checked={testGestureRepeat}
                  onChange={(event) => setTestGestureRepeat(event.target.checked)}
                  disabled={busy}
                />
                Also test one last-to-first repeat before returning to rest (optional).
              </label>
            )}
            <button type="button" onClick={testTrajectory} disabled={!canTest} className="mt-2 w-full rounded bg-amber-800 px-3 py-2 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40">
              {busy ? 'Working…' : 'Test full trajectory on robot'}
            </button>
            {['passed', 'failed'].includes(workspace.lifecycle?.test_status)
              && workspace.lifecycle?.test_evidence && (
              <div className={`mt-2 rounded border p-2 text-[11px] ${
                workspace.lifecycle.test_status === 'passed'
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-950'
                  : 'border-amber-300 bg-amber-50 text-amber-950'
              }`}>
                <h4 className="font-semibold">Measured differences from target</h4>
                <p className="mt-1">
                  Sensor threshold: {Number(workspace.lifecycle.test_evidence.threshold_rad).toFixed(3)} rad p95.
                  {' '}These readings inform review; a teacher can accept a visually verified motion that exceeds it.
                </p>
                <ul className="mt-1 grid gap-x-3 sm:grid-cols-2">
                  {Object.entries(
                    workspace.lifecycle.test_evidence.p95_error_rad_by_joint || {},
                  ).map(([jointName, error]) => (
                    <li key={jointName}>
                      {jointDisplayName(jointName)}:
                      {' '}{Number(error).toFixed(3)} rad p95
                      {Number(error) > Number(workspace.lifecycle.test_evidence.threshold_rad)
                        ? ' · over threshold'
                        : ' · within threshold'}
                    </li>
                  ))}
                </ul>
                <ul className="mt-1">
                  {(workspace.lifecycle.test_evidence.target_results || []).map((target, index) => {
                    const [jointName, error] = Object.entries(
                      target.p95_error_rad_by_joint || {},
                    ).reduce(
                      (worst, current) => (
                        Number(current[1]) > Number(worst[1]) ? current : worst
                      ),
                      ['', -Infinity],
                    );
                    return jointName ? (
                      <li key={`${target.target_index ?? index}-${jointName}`}>
                        Target {(target.target_index ?? index) + 1}: largest p95 difference
                        {' '}{Number(error).toFixed(3)} rad at {jointDisplayName(jointName)}.
                      </li>
                    ) : null;
                  })}
                </ul>
                {workspace.lifecycle.test_evidence.telemetry_quality && (
                  <p className="mt-1">
                    Telemetry samples: {workspace.lifecycle.test_evidence.sample_count ?? 'unavailable'}.
                    {' '}Review the full test evidence for target-by-target readings.
                  </p>
                )}
                <label className="flex items-start gap-1.5">
                  <input
                    type="checkbox"
                    checked={confirmObserved}
                    onChange={(event) => setConfirmObserved(event.target.checked)}
                    disabled={busy || workspace.lifecycle?.approved}
                  />
                  I personally observed this full physical motion; it completed as expected without collision, unexpected movement, or balance instability.
                </label>
                {workspace.lifecycle.test_status === 'failed' && (
                  <label className="mt-2 flex items-start gap-1.5">
                    <input
                      type="checkbox"
                      checked={confirmSensorDifferences}
                      onChange={(event) => setConfirmSensorDifferences(event.target.checked)}
                      disabled={busy || workspace.lifecycle?.approved}
                    />
                    I reviewed the sensor differences above and accept this motion based on my direct observation.
                  </label>
                )}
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
                <div className="mt-2 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={approveTrajectory}
                    disabled={
                      busy
                      || workspace.lifecycle?.approved
                      || !confirmObserved
                      || (workspace.lifecycle?.test_status === 'failed' && !confirmSensorDifferences)
                    }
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
              </div>
            )}
          </section>
          {!connected && <p className="mt-1 text-[11px] text-slate-600">Connect the Legacy G1 SDK before the physical trajectory test.</p>}
          {blocked && <p className="mt-1 text-[11px] text-slate-600">Another robot operation is active; robot testing is disabled.</p>}
          {message && <p role="status" className="mt-2 text-xs text-slate-700">{message}</p>}
        </footer>
      </section>
    </div>
  );
}
