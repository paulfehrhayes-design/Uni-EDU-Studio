# DUET

**Decoupled Upper- and Lower-Body Policies for VLA-Agnostic Loco-Manipulation on a Humanoid Robot**

A reinforcement-learning policy controls the twelve leg joints and the waist yaw of a
23-DOF Unitree G1, tracking commanded planar velocity, turning rate and a pelvis height
that spans a 0.73 m stand down to a 0.18 m crouch. The ten arm joints are excluded from
its action space and enter only as observed joint angles.

That controller is the single writer of the robot's low-level command topic. On every
cycle it copies the arm section of its outgoing message from a second topic
(`rt/arm_targets`) that any other process may publish to. Any policy able to write joint
targets can therefore move the arms while the legs keep balance, with no coordination
between the two and no shared training. We use this to run two separately trained
vision-language-action models, GR00T N1.7 and π0.5, on one unchanged locomotion
checkpoint.

https://github.com/bae-air-lab/DUET/raw/main/Robot.mp4

---

## Layout

| path | what it is |
|---|---|
| `src/tasks/duet/` | the DUET task: rewards, commands, curricula, symmetry, ablation switches |
| `src/tasks/common/mdp/` | MDP terms shared between tasks |
| `src/tasks/velocity/config/g1_23dof/` | the whole-body baseline the paper compares against |
| `src/assets/robots/unitree_g1/` | G1 and G1-23DOF model and constants |
| `deploy/robots/g1_23dof/` | the C++ controller that runs the exported policy on hardware |
| `exported/` | the deployed checkpoint, its ONNX export and its deployment contract |
| `vla_bridge/` | the scripts that publish VLA arm targets to `rt/arm_targets` |
| `scripts/` | training, play, export, evaluation and ablation tooling |

Only the Unitree G1 is included here. The upstream
[unitree_rl_mjlab](https://github.com/unitreerobotics/unitree_rl_mjlab) carries the other
robots.

## Install

Requires a CUDA GPU for training. MuJoCo Warp does the simulation.

```bash
git clone https://github.com/bae-air-lab/DUET.git
cd DUET
pip install -e .            # pulls mjlab==1.2.0 and mujoco-warp==3.5.0
```

## Train

```bash
PYTHONPATH=. python scripts/train.py Unitree-G1-23Dof-Duet-Flat \
    --agent.seed 1 --env.scene.num-envs 4096 --agent.run-name duet
```

`PYTHONPATH=.` matters on a machine where an editable `src` package from a sibling
checkout is installed; without it the scripts import that checkout's tasks.

Checkpoints land in `logs/rsl_rl/DUET_G1_23dof/<run>/`. Resuming continues the command,
arm-pose and entropy curricula where they stopped — every curriculum is keyed to the
global environment step counter, which is written into the checkpoint.

Watch a trained policy:

```bash
python scripts/play.py --task Unitree-G1-23Dof-Duet-Flat \
    --checkpoint-file logs/rsl_rl/DUET_G1_23dof/<run>/model_15500.pt
```

The whole-body baseline is `Unitree-G1-23Dof-Flat`, trained the same way.

The arm-robustness training recipe (asynchronous trapezoidal arm trajectories over
a safe workspace, staged curriculum, pelvis-anchor deadband, whole-body CoM support
term, diagnostics) is described in
[`documents/duet/arm_robustness.md`](documents/duet/arm_robustness.md). The eight
digital-twin acceptance scenarios run with:

```bash
PYTHONPATH=. python scripts/duet_arm_scenarios.py \
    --checkpoint logs/rsl_rl/DUET_G1_23dof/<run>/model_XXXX.pt
```

### Ablations

Each variant removes exactly one design choice and holds everything else fixed:

```
Unitree-G1-23Dof-Duet-Abl-Reference          full method
Unitree-G1-23Dof-Duet-Abl-NoSymmetry         no mirror symmetry
Unitree-G1-23Dof-Duet-Abl-NoHeightCmd        no height command
Unitree-G1-23Dof-Duet-Abl-NoArmCurriculum    no upper-body pose curriculum
```

`scripts/duet_ablation_table.py`, `duet_ablation_curves.py`, `duet_robustness_envelope.py`
and `duet_vs_wholebody.py` reproduce the paper's tables and figures.

## The deployed policy

`exported/` holds the checkpoint the paper deploys and evaluates on hardware:

| file | |
|---|---|
| `policy.onnx` | `obs [1, 71] → actions [1, 13]`, with the deployment contract in its metadata |
| `deploy_contract.json` | joint order, PD gains, action scales, observation layout, command ranges |
| `model_15500.pt` | the RL checkpoint, for resuming or fine-tuning |
| `env.yaml`, `agent.yaml` | the exact configuration it was trained under |

The checkpoint was selected by evaluating every saved checkpoint from iteration 10000
onward under a fixed protocol and ranking by fall rate first and tracking error second,
not by taking the final checkpoint — the last checkpoint of the run was the weakest of
those evaluated.

Export your own and verify it against the config the C++ controller will load:

```bash
python scripts/export_duet_onnx.py \
    --task Unitree-G1-23Dof-Duet-Flat \
    --checkpoint logs/rsl_rl/DUET_G1_23dof/<run>/model_15500.pt \
    --out-dir exported/my_export \
    --deploy-yaml deploy/robots/g1_23dof/config/policy/velocity/v0/params/deploy.yaml

python scripts/check_deploy_consistency.py \
    --onnx exported/my_export/policy.onnx \
    --deploy-yaml deploy/robots/g1_23dof/config/policy/velocity/v0/params/deploy.yaml
```

The checker exits 0 when the export and the deployment config agree and 1 when they do
not. Run it before putting a policy on the robot: the ONNX file alone records nothing
about the gains or joint order it was trained against, so a mismatch is otherwise
invisible until hardware.

## Deploy

```bash
cd deploy/robots/g1_23dof
mkdir build && cd build && cmake .. && make -j
```

The controller loads the exported policy, holds the finite-state machine and the
joint-level gains, and is the only writer of `rt/lowcmd`. It fills the thirteen
lower-body entries from the policy and the ten arm entries from the most recent message
on `rt/arm_targets`. If that stream goes quiet for 200 ms the arms fall back to an
operator-selected pose.

### DUET gateway on a G1 host

The modified controller entry point is `deploy/robots/g1_23dof/main.cpp`; CMake builds
it as `deploy/robots/g1_23dof/build/g1_ctrl`. It takes the DDS network interface via
`--network <interface>`. The CMake target expects the Unitree SDK2 C++ libraries,
`ddsc`/`ddscxx` and Iceoryx headers at the locations in its CMake file, Eigen,
Boost `program_options`, yaml-cpp, fmt, and zlib. ONNX Runtime is vendored for x86_64
and aarch64. The controller also loads its YAML and policy relative to the executable,
so keep the built binary inside this deployment tree.

On the robot host, build using that host's installed SDK/DDS toolchain. Then, as the
same non-root local user that runs the Uni-EDU backend, install a manually started
user unit, passing the interface used for G1 DDS:

```bash
cd deploy/robots/g1_23dof
python3 install_user_service.py --interface eth0
systemctl --user daemon-reload
```

Replace `eth0` with the actual G1-host interface. The installer checks that it exists
and that `build/g1_ctrl` and the configured policy are present. It writes
`~/.config/systemd/user/duet-g1-controller.service` with an **absolute**
`DUET_CONTROL_DIR=$HOME/.cache/uni-edu-duet` and `DUET_GATEWAY_ENABLED=true`. This is
the same-user default used by the backend when `DUET_CONTROL_DIR` is unset. The script
does not start or enable the service; inspect the unit and only start it when an
operator is ready:

```bash
systemctl --user start duet-g1-controller.service
systemctl --user status duet-g1-controller.service
journalctl --user -u duet-g1-controller.service
```

`g1_ctrl` initializes the robot connection and starts its FSM in **Handoff**. This
state copies fresh measured joint positions into the command buffer but does not
publish `rt/lowcmd`; it also remains non-publishing if low-state times out. Handoff
does not establish the robot's physical posture or whether a mode transition is
appropriate. If the robot is already in `Velocity`, leave it there; do not press
L1+Up (or F1) to send it back through `FixStand`. If the actual controller state
cannot be verified, do not guess at a transition based on the missing gateway.
Only a qualified onsite operator who has verified the robot and controller state
may use the configured L1+Up/F1 transition into `FixStand`, followed by R2+X to
enter `Velocity`, when the model-specific procedure requires it. L1+A selects the
damped `Passive` state; it is not a zero-torque command. The rebuilt local gateway
reports the active FSM and accepts only transitions present in the deployed state
graph while the app holds its control lease. Teacher controls wait for FixStand's
three-second posture interpolation before enabling the FixStand-to-Velocity
transition. Active FixStand/Velocity requests remain behind the separate hardware
acceptance gate; passive is available as a damped stop state. A running service by
itself is not evidence that the app can reach the gateway or verify physical
posture. The interface check does not prove DDS connectivity, and this software
handoff is not physical-safety acceptance.
Never enable the unit at boot. Before stopping the unit, use the app's explicit stop
and have the operator return the controller to Passive; a systemd stop is not an
emergency stop.

## Running a VLA on top

`vla_bridge/` holds the two scripts that make a manipulation policy drive the arms. Each
constructs `G1_23_ArmController(lowcmd_topic="rt/arm_targets")` instead of writing
`rt/lowcmd`, so the RL controller stays the sole writer of the robot's command message:

- `eval_g1_groot_2cam_hybrid.py` — GR00T N1.7
- `eval_g1_pi_2cam_hybrid.py` — π0.5

They are the whole integration. Everything else they use is a dependency:

1. [Isaac-GR00T](https://github.com/NVIDIA/Isaac-GR00T) for the policy server
   (`gr00t.policy.server_client`)
2. [unitree_lerobot](https://github.com/unitreerobotics/unitree_lerobot) for the arm and
   hand controllers and the image server
3. `unitree_sdk2py` for DDS

**The bridge needs our modifications to `unitree_lerobot`.** They are in
`vla_bridge/unitree_lerobot_eval_robot.patch` and touch nine files under
`unitree_lerobot/eval_robot/` — the arm controller's configurable command topic, the
image server, and the Dex3-1 hand gains. Stock upstream will not work:

```bash
cd /path/to/unitree_lerobot
git apply /path/to/DUET/vla_bridge/unitree_lerobot_eval_robot.patch
```

Vision is a head-mounted RealSense D455 for the wide view over the scene and a
wrist-mounted D405 for close range during grasping.

Run the locomotion controller first, then the bridge. The locomotion policy is never
restarted, never told which model is publishing, and never receives the arm targets or a
task description.

The unit-generator checks can be run without a robot or controller binary:

```bash
python3 -m unittest discover -s tests -p 'test_install_user_service.py' -v
```

## Licence

This repository builds on [unitree_rl_mjlab](https://github.com/unitreerobotics/unitree_rl_mjlab)
and [mjlab](https://github.com/mujocolab/mjlab). See `LICENCE` and `doc/license/` for the
upstream terms, including those for the bundled ONNX Runtime binaries in
`deploy/thirdparty/`.
