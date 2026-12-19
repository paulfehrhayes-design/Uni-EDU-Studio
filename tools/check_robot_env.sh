#!/usr/bin/env bash
# Read-only check of the robot's software against ROBOT_TARGET.md.
# Changes nothing and needs no sudo. Run on the robot:
#   bash tools/check_robot_env.sh
# Exit code: 0 if no FAIL results, 1 otherwise.

set -uo pipefail

SDK_ENV_DIR="${G1_SDK_ENV_DIR:-$HOME/venvs/g1-sdk}"
SDK_PYTHON="$SDK_ENV_DIR/bin/python"
CYCLONEDDS_DIR="${CYCLONEDDS_HOME:-$HOME/cyclonedds/install}"

fail_count=0
warn_count=0

pass() { printf '  PASS  %s\n' "$*"; }
warn() { printf '  WARN  %s\n' "$*"; warn_count=$((warn_count + 1)); }
fail() { printf '  FAIL  %s\n' "$*"; fail_count=$((fail_count + 1)); }
info() { printf '  INFO  %s\n' "$*"; }
section() { printf '\n== %s\n' "$*"; }

# Runs a command the way an interactive terminal would (loads ~/.bashrc,
# conda init, nvm), so results match what a person typing in a shell sees.
in_user_shell() {
  bash -ic "$1" 2>/dev/null | tail -n 1
}

first_line() { "$@" 2>&1 | head -n 1; }

section "Operating system"
if [[ -r /etc/os-release ]]; then
  # shellcheck disable=SC1091
  source /etc/os-release
  if [[ "${ID:-}" == "ubuntu" && "${VERSION_ID:-}" == "20.04" ]]; then
    pass "Ubuntu ${VERSION_ID} (${PRETTY_NAME:-})"
  else
    fail "Expected Ubuntu 20.04, found ${PRETTY_NAME:-unknown}"
  fi
else
  fail "Cannot read /etc/os-release (is this the robot?)"
fi
arch="$(uname -m)"
if [[ "$arch" == "aarch64" ]]; then pass "Architecture $arch"; else fail "Expected aarch64, found $arch"; fi
info "Kernel $(uname -r)"

section "NVIDIA JetPack / L4T"
if [[ -r /etc/nv_tegra_release ]]; then
  l4t="$(head -n 1 /etc/nv_tegra_release)"
  if [[ "$l4t" == *"R35"*"REVISION: 3.1"* ]]; then pass "L4T R35.3.1 (JetPack 5.1.1)"; else warn "Unexpected L4T release: $l4t"; fi
else
  warn "/etc/nv_tegra_release not found; cannot confirm JetPack version"
fi
if [[ -x /usr/local/cuda/bin/nvcc ]]; then
  info "CUDA: $(/usr/local/cuda/bin/nvcc --version | grep -o 'release [0-9.]*')"
fi

section "Python"
if [[ -x /usr/bin/python3 ]]; then
  sys_py="$(/usr/bin/python3 -V 2>&1)"
  if [[ "$sys_py" == "Python 3.8"* ]]; then pass "System $sys_py (/usr/bin/python3)"; else warn "System python is $sys_py, expected 3.8"; fi
else
  fail "/usr/bin/python3 not found"
fi

shell_py_path="$(in_user_shell 'command -v python3')"
shell_py_version="$(in_user_shell 'python3 -V')"
if [[ "$shell_py_path" == "/usr/bin/python3" ]]; then
  pass "A terminal's python3 is the system python ($shell_py_version)"
else
  warn "A terminal's python3 is $shell_py_path ($shell_py_version), not /usr/bin/python3. Scripts that call a plain python3 will use it."
fi

conda_bin="$(in_user_shell 'command -v conda')"
if [[ -z "$conda_bin" ]]; then
  for candidate in "$HOME/miniforge3/bin/conda" "$HOME/miniconda3/bin/conda" "$HOME/anaconda3/bin/conda"; do
    [[ -x "$candidate" ]] && conda_bin="$candidate" && break
  done
fi
if [[ -n "$conda_bin" ]]; then
  auto_activate="$("$conda_bin" config --show auto_activate_base 2>/dev/null | awk '{print $2}')"
  if [[ -z "$auto_activate" ]]; then
    auto_activate="$("$conda_bin" config --show auto_activate 2>/dev/null | awk '{print $2}')"
  fi
  if [[ "$auto_activate" == "False" ]]; then
    pass "Conda base auto-activation is off ($conda_bin)"
  else
    warn "Conda base auto-activates (value: ${auto_activate:-unknown}). Fix: conda config --set auto_activate_base false"
  fi
else
  info "Conda not found"
fi

section "Backend venv ($SDK_ENV_DIR)"
if [[ -x "$SDK_PYTHON" ]]; then
  venv_py="$("$SDK_PYTHON" -V 2>&1)"
  pass "Backend venv $venv_py. Record this version in ROBOT_TARGET.md."
  info "venv points to $(readlink -f "$SDK_PYTHON")"
  if CYCLONEDDS_HOME="$CYCLONEDDS_DIR" "$SDK_PYTHON" -c \
      "from unitree_sdk2py.core.channel import ChannelFactoryInitialize; from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient" \
      >/dev/null 2>&1; then
    pass "unitree_sdk2py imports"
  else
    fail "unitree_sdk2py does not import in the backend venv"
  fi
  "$SDK_PYTHON" - <<'PY' 2>/dev/null | while IFS= read -r line; do info "$line"; done
import importlib
for name in ("fastapi", "uvicorn", "pydantic", "httpx", "numpy", "cyclonedds"):
    try:
        module = importlib.import_module(name)
        print(f"{name} {getattr(module, '__version__', '(version unknown)')}")
    except Exception as error:
        print(f"{name} MISSING ({type(error).__name__})")
PY
else
  fail "Backend venv python not found at $SDK_PYTHON (set G1_SDK_ENV_DIR if it lives elsewhere)"
fi

section "CycloneDDS"
if compgen -G "$CYCLONEDDS_DIR/lib*/libddsc.so*" >/dev/null; then
  pass "libddsc found under $CYCLONEDDS_DIR"
else
  fail "libddsc not found under $CYCLONEDDS_DIR"
fi
if [[ -d "$HOME/cyclonedds/.git" ]]; then
  info "CycloneDDS source: $(git -C "$HOME/cyclonedds" describe --tags --always 2>/dev/null)"
fi

section "ROS on the host"
if grep -nE '^[^#]*source +/opt/ros/' "$HOME/.bashrc" 2>/dev/null; then
  warn "~/.bashrc sources a host ROS install (lines above). This changes PYTHONPATH for every program started from a terminal."
else
  pass "~/.bashrc does not source host ROS"
fi
info "Host ROS installs: $(ls /opt/ros 2>/dev/null | tr '\n' ' ')"

section "Node / npm"
node_version="$(in_user_shell 'node -v')"
npm_version="$(in_user_shell 'npm -v')"
if [[ "$node_version" == v22.* ]]; then pass "Node $node_version"; else fail "Expected Node 22.x, found ${node_version:-none}"; fi
if [[ "$npm_version" == 10.* ]]; then pass "npm $npm_version"; else warn "Expected npm 10.x, found ${npm_version:-none}"; fi

section "Tools and services"
uv_version="$(in_user_shell 'uv --version')"
if [[ -n "$uv_version" ]]; then pass "$uv_version"; else warn "uv not found"; fi
if command -v docker >/dev/null 2>&1; then pass "$(first_line docker --version)"; else warn "docker not found"; fi
if id -nG | grep -qw docker; then info "User is in the docker group"; else info "User is not in the docker group (docker needs sudo)"; fi
if command -v ollama >/dev/null 2>&1; then
  info "$(first_line ollama --version)"
  info "ollama.service: $(systemctl is-active ollama 2>/dev/null)"
fi
info "git $(git --version | awk '{print $3}'), cmake $(cmake --version 2>/dev/null | head -n 1 | awk '{print $3}'), gcc $(gcc -dumpfullversion 2>/dev/null)"
info "uni-edu-studio.service: $(systemctl --user is-active uni-edu-studio 2>/dev/null)"

section "Summary"
printf '  %d FAIL, %d WARN\n' "$fail_count" "$warn_count"
[[ "$fail_count" -eq 0 ]]
