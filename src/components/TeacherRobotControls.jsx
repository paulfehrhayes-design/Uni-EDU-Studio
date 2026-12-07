const LEGACY_ACTIONS = [
  { section: 'Posture / FSM', label: 'Stand / ready', code: 'robot.stand()' },
  { section: 'Posture / FSM', label: 'Squat → stand', code: 'robot.squat_to_stand()' },
  { section: 'Posture / FSM', label: 'Lie → stand', code: 'robot.lie_to_stand()' },
  { section: 'Posture / FSM', label: 'Stand → squat', code: 'robot.stand_to_squat()' },
  { section: 'Walk / turn', label: 'Forward · 1 step', code: 'robot.walk(1)' },
  { section: 'Walk / turn', label: 'Backward · 1 step', code: 'robot.backward(1)' },
  { section: 'Walk / turn', label: 'Sidestep left · 1', code: 'robot.sidestep("left", 1)' },
  { section: 'Walk / turn', label: 'Sidestep right · 1', code: 'robot.sidestep("right", 1)' },
  { section: 'Walk / turn', label: 'Turn left · 45°', code: 'robot.turn("left", 45)' },
  { section: 'Walk / turn', label: 'Turn right · 45°', code: 'robot.turn("right", 45)' },
  { section: 'Arms / gestures', label: 'Release arms', code: 'robot.arm_action("release arm")' },
  { section: 'Arms / gestures', label: 'Hands up', code: 'robot.arm_action("hands up")' },
  { section: 'Arms / gestures', label: 'Clap', code: 'robot.arm_action("clap")' },
  { section: 'Arms / gestures', label: 'Wave', code: 'robot.arm_action("high wave")' },
];

const LEGACY_MODE_ACTIONS = [
  { mode: 'zero_movement', label: 'Zero movement', input: 'L2 + Y' },
  { mode: 'damping', label: 'Damping', input: 'L2 + B' },
  { mode: 'locked_standing', label: 'Locked standing', input: 'L2 + ↑' },
  { mode: 'running', label: 'Running', input: 'R2 + A' },
];

export default function TeacherRobotControls({
  connected,
  busy,
  stopBusy,
  transitionStatus,
  onRun,
  onStop,
  onModeTransition,
}) {
  return (
    <div data-testid="teacher-robot-controls" className="min-h-0 flex-1 space-y-3 overflow-y-auto text-slate-100">
      <div className="rounded-lg border border-amber-400/50 bg-amber-950/40 p-3 text-xs text-amber-100">
        Physical robot controls. Keep the area clear, supervise continuously, and keep the independent emergency stop reachable.
        Each movement command is bounded and asks for teacher confirmation.
      </div>

      <section className="space-y-2 rounded-lg border border-cyan-500/40 bg-slate-900 p-3">
        <h2 className="text-sm font-semibold text-cyan-100">Legacy mode transitions · handheld inputs</h2>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {LEGACY_MODE_ACTIONS.map((action) => (
            <button
              key={action.mode}
              type="button"
              disabled={!connected || busy || stopBusy}
              onClick={() => onModeTransition(action)}
              className="rounded-md border border-cyan-700 bg-cyan-950/60 px-3 py-2 text-left text-xs font-semibold text-cyan-100 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <span className="block">{action.label}</span>
              <span className="mt-1 block font-normal text-cyan-200/80">{action.input}</span>
            </button>
          ))}
        </div>
        <p className="text-[11px] text-slate-400">
          Sends a short wireless-controller input pulse. The app cannot verify the resulting robot mode; check the robot state onsite before continuing.
        </p>
        {transitionStatus && (
          <p className="text-xs text-cyan-100" role="status" aria-live="polite">{transitionStatus}</p>
        )}
      </section>

      {['Posture / FSM', 'Walk / turn', 'Arms / gestures'].map((section) => (
        <section key={section} className="space-y-2 rounded-lg border border-slate-700 bg-slate-900 p-3">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-300">{section}</h2>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {LEGACY_ACTIONS.filter((action) => action.section === section).map((action) => (
              <button
                key={action.code}
                type="button"
                disabled={!connected || stopBusy}
                onClick={() => onRun(action)}
                className="rounded-md border border-slate-600 bg-slate-800 px-2 py-2 text-left text-xs text-white hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {action.label}
              </button>
            ))}
          </div>
        </section>
      ))}

      <button
        type="button"
        disabled={!connected || stopBusy}
        onClick={onStop}
        className="w-full rounded-md bg-red-700 px-3 py-2 text-sm font-bold text-white hover:bg-red-600 disabled:cursor-not-allowed disabled:opacity-40"
      >
        Stop robot motion
      </button>
      <p className="text-[11px] text-amber-200">
        Legacy stop requests locomotion stop and interrupts supported low-level arm sequences. Accepted arm presets or FSM/mode transitions may continue; use the independent emergency stop if movement persists.
      </p>
    </div>
  );
}
