# Robot target environment

This file is the single source of truth for the software on the Unitree G1 onboard computer (PC2). Dev containers, lock files, CI, and installer scripts should all target these versions. If the robot's software changes, update this file in the same PR.

To check a robot against this file, run on the robot:

```bash
bash tools/check_robot_env.sh
```

The script is read-only. It changes nothing and needs no `sudo`.

## Target versions

| Component | Target | Used by |
|---|---|---|
| OS | Ubuntu 20.04, arm64 (aarch64) | Everything |
| NVIDIA stack | JetPack 5.1.1 / L4T R35.3.1, CUDA 11.4 | GPU work (voice service, Ollama) |
| Backend Python | **TBD**: output of `~/venvs/g1-sdk/bin/python -V` (expected 3.12) | Backend service, Unitree SDK bindings, lock file |
| Backend venv path | `~/venvs/g1-sdk` | `install_g1_service.sh` (`G1_SDK_ENV_DIR`) |
| System Python | 3.8, `/usr/bin/python3` | Host OS tools only. Do not install app packages here. |
| Node / npm | 22.23 / 10.9 | Frontend build |
| CycloneDDS | 0.10.x, installed at `~/cyclonedds/install` | `unitree_sdk2py` (`CYCLONEDDS_HOME`) |
| ROS 2 | Humble, inside Docker only | LiDAR, camera, SLAM, Nav2 |
| Docker | 26.x, services run as root | ROS container |
| uv | 0.13.x | Creates venvs and installs locked dependencies |
| Ollama | 0.40.x, system service | Voice service LLM |

## Rules

1. **Never rely on a plain `python3` or `python`.** Scripts must call an explicit interpreter, such as `"$G1_SDK_ENV_DIR/bin/python"`.
2. **Miniforge base must not auto-activate** on the robot (`conda config --set auto_activate_base false`). Otherwise `python3` in a shell is Python 3.14.
3. **Do not source ROS on the host** (`/opt/ros/foxy`, `/opt/ros/noetic`) in `~/.bashrc`. ROS Humble runs in Docker, and a sourced host ROS changes `PYTHONPATH` for every program started from that shell.
4. **The voice service gets its own environment.** Never install `torch` or the speech packages into `g1-sdk`.

## Known limits

- **GPU PyTorch** for this JetPack exists only for Python 3.8 (`torch-2.0.0+nv23.05-cp38`). PyTorch installed with pip on Python 3.10+ runs CPU-only.
- **Host build tools are old** (cmake 3.16, gcc 9.4, git 2.25). Anything that needs a newer toolchain should be built in a container or in CI.
- **The user is not in the `docker` group.** `docker` commands need `sudo`. The systemd services already run Docker as root.
