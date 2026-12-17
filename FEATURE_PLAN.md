# Feature plan: match dev and robot environments

**Branch:** `feature/match-environments`
**Goal:** Make installing and updating Uni-EDU Studio on the G1 robot predictable. Code that works in development should work on the robot without version conflicts.

## Background

Installing this repo on the G1's onboard computer (PC2) regularly fails with Python, Node, and library version conflicts. The causes:

1. **`python3` means three different things on the robot.** A plain `python3` in a robot terminal runs Python 3.14 (Miniforge base env, auto-activated). The Unitree SDK uses system Python 3.8, and the backend service runs from the `~/venvs/g1-sdk` venv. The installer scripts call a plain `python3` about 20 times, so they run under whichever interpreter happens to be active.
2. **The dev environment does not match the robot.** `.devcontainer` uses the generic `universal:2` image, which has different Ubuntu, Python, and Node versions than the robot.
3. **The robot builds everything itself:** `npm install`, `pip install`, and compiling librealsense and Livox with an old toolchain (cmake 3.16, gcc 9.4). Every one of these steps can fail.
4. **Code and student data share a folder.** `classroom.db` lives in `backend/`, next to the code, so updating the code can overwrite student data.
5. **The AI voice service doesn't fit the robot's GPU software.** NVIDIA's GPU PyTorch for this robot only exists for Python 3.8, but the voice service needs Python 3.10+ and `torch==2.7.1`, which runs CPU-only on Jetson.

## Robot software (measured)

| Component | Version |
|---|---|
| OS | Ubuntu 20.04.6, kernel 5.10, arm64 |
| NVIDIA stack | JetPack 5.1.1 (L4T R35.3.1), CUDA 11.4, cuDNN 8.6, TensorRT 8.5 |
| Python (system) | 3.8, `/usr/bin/python3`, used by the Unitree SDK |
| Python (default shell) | 3.14, from the auto-activated Miniforge base env |
| Backend Python | `~/venvs/g1-sdk/bin/python` (created with uv) |
| GPU PyTorch | `torch-2.0.0+nv23.05-cp38`, Python 3.8 only |
| Node / npm | 22.23 / 10.9 |
| Ollama | 0.40.16, runs as a system service |
| ROS 2 | Humble in Docker; Foxy and Noetic installed on the host |
| Docker | 26.1.3 (services run as root; user is not in the `docker` group) |
| Build tools | git 2.25, cmake 3.16, gcc 9.4 |
| uv | 0.13.10 |

The full target spec lives in [ROBOT_TARGET.md](ROBOT_TARGET.md).

## Principles

- **One environment per stack.** The backend and SDK, ROS (in Docker), and the voice service each get their own environment, and they talk over HTTP.
- **Build off-robot.** The robot receives built, tested release bundles. It does not compile or resolve dependencies.
- **Pin everything.** Node, Python, and every package are locked to exact versions.
- **Code and data are separate.** Deploying new code never touches the classroom database.

## Phases

### Phase 0: Settle the robot's environment
- [ ] Turn off Miniforge auto-activation on the robot: `conda config --set auto_activate_base false`
- [ ] Record the backend venv's Python version: `~/venvs/g1-sdk/bin/python -V`
- [x] Add [ROBOT_TARGET.md](ROBOT_TARGET.md) as the single source of truth for target versions
- [x] Add [tools/check_robot_env.sh](tools/check_robot_env.sh), a read-only script that checks the robot against the target
- [ ] Run the check on the robot and update `ROBOT_TARGET.md` with the results

### Phase 1: Make dev match the robot
- [ ] Replace `.devcontainer` with an arm64 `ubuntu:20.04` image. It runs natively on Apple Silicon. It installs Node 22.23, uv with the robot venv's Python version, CycloneDDS 0.10.x, and `unitree_sdk2_python`.
- [ ] Add `.nvmrc`, `.python-version`, and `engines` in `package.json`

The devcontainer cannot reproduce the Jetson GPU or the robot's network hardware. Everything else (installing, building, running the backend, tests) should behave the same as on the robot.

### Phase 2: Lock dependency versions
- [ ] Frontend: always use `npm ci` (with the existing `package-lock.json`), never `npm install`
- [ ] Backend: generate `backend/requirements.lock` for the robot's platform:
  ```bash
  uv pip compile backend/requirements.txt -o backend/requirements.lock \
    --python-version <venv version> --python-platform aarch64-unknown-linux-gnu
  ```
- [ ] Install on the robot with `uv pip sync backend/requirements.lock`

### Phase 3: Fix the installer scripts
- [ ] Replace every plain `python3` in `install_g1_lidar.sh` and `install_g1_service.sh` with an explicit interpreter
- [ ] Read the classroom DB location from `UNI_EDU_DATA_DIR`, defaulting to `~/.local/share/uni-edu-studio`, and migrate the existing `backend/classroom.db` there
- [ ] Skip the npm steps when a prebuilt frontend (`backend/static/index.html`) is present

### Phase 4: Build in CI
- [ ] Add a GitHub Action on an arm64 runner that uses the Phase 1 image to run `npm ci && npm run build` and the backend tests
- [ ] Produce two release bundles:
  - `core`: backend, built frontend, lock file, robot model, `motion_library`
  - `sensors`: `core` plus `backend/ros/` and the vendored Livox, RealSense, and SLAM sources
- [ ] Build the ROS Humble Docker image once in CI and ship it to the robot (registry or `docker save`), so the robot never compiles librealsense or Livox

### Phase 5: One-command deploy with rollback
- [ ] Add `deploy.sh <robot-ip>`. It copies the bundle to `~/uni-edu-studio/releases/<version>/`, runs `uv pip sync`, points the `current` symlink at the new release, restarts the service, and runs a health check. If the health check fails, it points `current` back at the previous release.

### Phase 6: Give the voice service its own environment
- [ ] Check whether Ollama uses the GPU: run a model, then `ollama ps` (it should show `100% GPU`), or watch `tegrastats`
- [ ] Give the voice service its own venv and systemd service, separate from `g1-sdk`
- [ ] Pick a performance path:
  - **CPU now:** Kokoro is small (~82M parameters) and runs fine on CPU; use Whisper `base` or `small` with `int8`
  - **GPU later:** use `jetson-containers` images for L4T R35.3.1 (CUDA 11.4 builds)
  - **Offload:** run speech-to-text and the LLM on a separate machine on the same network

### Phase 7: Repo cleanup
- [ ] Move `ai-agent/research/` (about 27k files) out of the repo and keep links in a README
- [ ] Move the large recorded-motion JSON files, images, and zips into GitHub Releases or Git LFS

## Order

Do Phases 0, 2, and 3 first: they are cheap and remove most day-to-day breakage. Then do Phases 1 and 4 together, then Phase 5. Phase 6 can run in parallel once the Ollama GPU check is done.
