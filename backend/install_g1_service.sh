#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SDK_ENV_DIR="${G1_SDK_ENV_DIR:-$HOME/venvs/g1-sdk}"
if [[ ! -x "$SDK_ENV_DIR/bin/python" ]]; then
  SDK_ENV_DIR="$HOME/venvs/g1-sdk-py312"
fi
PYTHON="$SDK_ENV_DIR/bin/python"
UNITREE_INTERFACE="${UNITREE_INTERFACE:-eth0}"

if [[ ! -x "$PYTHON" ]]; then
  echo "Unitree SDK virtual environment not found. Set G1_SDK_ENV_DIR to its path." >&2
  exit 1
fi
if ! command -v npm >/dev/null 2>&1; then
  echo "Node.js and npm are required for the initial frontend build." >&2
  exit 1
fi

LIDAR_CONFIGURED=0
LIDAR_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/uni-edu-studio"
LIDAR_ENV_FILE="$LIDAR_CONFIG_DIR/lidar.env"
LIDAR_PREVIOUSLY_INSTALLED=0
if [[ -f "$LIDAR_CONFIG_DIR/lidar-installed" && -f "$LIDAR_ENV_FILE" ]]; then
  LIDAR_PREVIOUSLY_INSTALLED=1
fi
if [[ "${INSTALL_G1_LIDAR:-0}" == "1" ]]; then
  if bash "$PROJECT_DIR/backend/install_g1_lidar.sh"; then
    LIDAR_CONFIGURED=1
  else
    echo "ERROR: requested LiDAR/ROS setup did not complete; stopping before reporting app setup success." >&2
    if [[ "$LIDAR_PREVIOUSLY_INSTALLED" == "1" ]]; then
      echo "The previous LiDAR installation/configuration may still be present; inspect its services and logs." >&2
    fi
    exit 1
  fi
elif [[ -f "$LIDAR_CONFIG_DIR/lidar-installed" ]]; then
  LIDAR_CONFIGURED=1
fi

echo "Checking Unitree SDK imports using $PYTHON"
CYCLONEDDS_HOME="$HOME/cyclonedds/install" "$PYTHON" -c \
  "from unitree_sdk2py.core.channel import ChannelFactoryInitialize; from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient"

echo "Installing backend dependencies"
"$PYTHON" -m pip install -r "$PROJECT_DIR/backend/requirements.txt"

MOTION_RUNTIME_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/uni-edu-studio/motion"
MOTION_BUILD_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/uni-edu-studio/ruckig-build"
RUCKIG_WORKER_READY=0
RUCKIG_DISK_KB="$(df -Pk "$HOME" | awk 'NR == 2 {print $4}')"
RUCKIG_RAM_KB="$(awk '/MemAvailable:/ {print $2; exit}' /proc/meminfo)"
if [[ -z "$RUCKIG_DISK_KB" || "$RUCKIG_DISK_KB" -lt 524288 ||
      -z "$RUCKIG_RAM_KB" || "$RUCKIG_RAM_KB" -lt 786432 ]]; then
  echo "WARNING: Ruckig build skipped; at least 512 MiB free disk and 768 MiB available RAM are required." >&2
elif ! command -v cmake >/dev/null 2>&1 || ! command -v c++ >/dev/null 2>&1; then
  echo "CMake/C++ compiler missing; requesting only the build tools (no Python/CUDA/JetPack changes)."
  if sudo -A apt-get update &&
     sudo -A apt-get install -y cmake g++; then
    echo "C++ build tools installed."
  else
    echo "WARNING: Could not install CMake/C++ build tools; Ruckig naturalization will remain unavailable." >&2
  fi
fi

RUCKIG_CXX_COMPILER="${CXX:-}"
if [[ -z "$RUCKIG_CXX_COMPILER" ]]; then
  for candidate in g++-13 g++-12 g++-11 g++-10 clang++-16 clang++-15 clang++-14 c++; do
    if command -v "$candidate" >/dev/null 2>&1; then
      RUCKIG_CXX_COMPILER="$(command -v "$candidate")"
      break
    fi
  done
fi

if [[ "$RUCKIG_WORKER_READY" == "0" ]] &&
   command -v cmake >/dev/null 2>&1 && command -v c++ >/dev/null 2>&1 &&
   [[ -n "$RUCKIG_CXX_COMPILER" ]] &&
   [[ -n "$RUCKIG_DISK_KB" && "$RUCKIG_DISK_KB" -ge 524288 &&
      -n "$RUCKIG_RAM_KB" && "$RUCKIG_RAM_KB" -ge 786432 ]]; then
  echo "Building vendored, local Ruckig trajectory worker."
  if cmake -S "$PROJECT_DIR/backend/motion_processing" -B "$MOTION_BUILD_DIR" \
       -DCMAKE_BUILD_TYPE=Release \
       -DCMAKE_CXX_COMPILER="$RUCKIG_CXX_COMPILER" &&
     cmake --build "$MOTION_BUILD_DIR" --target arm_motion_ruckig -j1 &&
     cmake --install "$MOTION_BUILD_DIR" --prefix "$MOTION_RUNTIME_DIR"; then
    RUCKIG_WORKER_READY=1
  else
    echo "WARNING: The onboard toolchain could not build the Ruckig worker; motion naturalization is disabled." >&2
  fi
fi

mkdir -p "$LIDAR_CONFIG_DIR"
FRONTEND_DEPENDENCIES_SIGNATURE="$(
  sha256sum "$PROJECT_DIR/package.json" "$PROJECT_DIR/package-lock.json" \
    | sha256sum | awk '{print $1}'
)"
FRONTEND_DEPENDENCIES_MARKER="$LIDAR_CONFIG_DIR/frontend-dependencies.sha256"
cd "$PROJECT_DIR"
if [[ ! -d "$PROJECT_DIR/node_modules" ||
      ! -f "$FRONTEND_DEPENDENCIES_MARKER" ||
      "$(cat "$FRONTEND_DEPENDENCIES_MARKER")" != "$FRONTEND_DEPENDENCIES_SIGNATURE" ]]; then
  echo "Preparing hosted frontend dependencies (cached packages are preferred)"
  if ! npm install --prefer-offline --no-audit --no-fund; then
    echo "Frontend dependency installation failed; see npm output above." >&2
    exit 1
  fi
  FRONTEND_DEPENDENCIES_SIGNATURE="$(
    sha256sum "$PROJECT_DIR/package.json" "$PROJECT_DIR/package-lock.json" \
      | sha256sum | awk '{print $1}'
  )"
  printf '%s\n' "$FRONTEND_DEPENDENCIES_SIGNATURE" > "$FRONTEND_DEPENDENCIES_MARKER"
else
  echo "Frontend dependencies are unchanged; reusing node_modules."
fi
bash "$PROJECT_DIR/backend/build_frontend.sh"

UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"
cat > "$UNIT_DIR/uni-edu-studio.service" <<EOF
[Unit]
Description=Uni EDU Studio G1 robot control backend
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
Environment=CYCLONEDDS_HOME=$HOME/cyclonedds/install
Environment=UNITREE_DOMAIN_ID=0
Environment=UNITREE_INTERFACE=$UNITREE_INTERFACE
Environment=UNI_EDU_PORT=5179
$(if [[ "$RUCKIG_WORKER_READY" == "1" ]]; then printf 'Environment=UNI_EDU_RUCKIG_WORKER=%s/bin/arm_motion_ruckig\n' "$MOTION_RUNTIME_DIR"; fi)
ExecStart=$PYTHON $PROJECT_DIR/backend/server.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

if [[ "$LIDAR_CONFIGURED" == "1" || -f "$LIDAR_ENV_FILE" ]]; then
  python3 - "$UNIT_DIR/uni-edu-studio.service" "$LIDAR_ENV_FILE" "$LIDAR_CONFIGURED" <<'PY'
from pathlib import Path
import sys

unit_path = Path(sys.argv[1])
environment_file = sys.argv[2]
lidar_setup_succeeded = sys.argv[3] == "1"
unit = unit_path.read_text(encoding="utf-8")
environment = Path(environment_file).read_text(encoding="utf-8").splitlines()
settings = dict(line.split("=", 1) for line in environment if "=" in line)
runtime = settings.get("G1_LIDAR_ROS_RUNTIME", "")
driver_required = settings.get("G1_LIDAR_DRIVER_REQUIRED", "1") == "1"
if lidar_setup_succeeded and runtime == "host":
    dependencies = []
    if driver_required:
        dependencies.append("uni-edu-lidar-driver.service")
    dependencies.append("uni-edu-lidar-provider.service")
    if dependencies:
        dependency_list = " ".join(dependencies)
        unit = unit.replace(
            "Wants=network-online.target\n",
            f"Wants=network-online.target {dependency_list}\n",
        )
        unit = unit.replace(
            "After=network-online.target\n",
            f"After=network-online.target {dependency_list}\n",
        )
unit = unit.replace("[Service]\n", f"[Service]\nEnvironmentFile={environment_file}\n")
unit_path.write_text(unit, encoding="utf-8")
PY
fi

systemctl --user daemon-reload
if [[ "$LIDAR_CONFIGURED" == "1" ]]; then
  DRIVER_SETTING="$(grep '^G1_LIDAR_DRIVER_REQUIRED=' "$LIDAR_ENV_FILE" || printf 'G1_LIDAR_DRIVER_REQUIRED=1')"
  DRIVER_REQUIRED="${DRIVER_SETTING#*=}"
  if grep -q '^G1_LIDAR_ROS_RUNTIME=host$' "$LIDAR_ENV_FILE"; then
    if [[ "$DRIVER_REQUIRED" == "1" ]]; then
      systemctl --user enable --now uni-edu-lidar-driver.service
    else
      echo "Reusing the discovered ROS point-cloud stream; no Livox driver service will be started."
    fi
    systemctl --user enable --now uni-edu-lidar-provider.service
  fi
  if ! grep -q '^G1_LIDAR_AXIS_CONFIRMED=1$' "$LIDAR_ENV_FILE" ||
     ! grep -q '^G1_DISTANCE_CALIBRATION_CONFIRMED=1$' "$LIDAR_ENV_FILE"; then
    if [[ "$DRIVER_REQUIRED" == "1" ]]; then
      echo "MID-360 driver installed for diagnostics; distance provider/conditions remain disabled pending axis and metric calibration verification."
    else
      echo "Existing sensor stream is available for diagnostics; physical distance conditions remain disabled pending verified calibration."
    fi
  else
    echo "Sensor provider service is installed. Fresh sensor data will be checked only after a teacher clicks Connect."
  fi
elif [[ -f "$LIDAR_ENV_FILE" ]]; then
  echo "LiDAR setup did not complete; reusing the saved provider configuration for diagnostics."
  SAVED_ROS_RUNTIME="$(awk -F= '$1 == "G1_LIDAR_ROS_RUNTIME" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
  if [[ "$SAVED_ROS_RUNTIME" == "container" ]]; then
    PROVIDER_SERVICE_MANAGER=(sudo systemctl)
  elif [[ "$SAVED_ROS_RUNTIME" == "host" ]]; then
    PROVIDER_SERVICE_MANAGER=(systemctl --user)
  else
    PROVIDER_SERVICE_MANAGER=()
  fi
  if [[ "${#PROVIDER_SERVICE_MANAGER[@]}" -gt 0 ]] &&
     "${PROVIDER_SERVICE_MANAGER[@]}" cat uni-edu-lidar-provider.service >/dev/null 2>&1; then
    echo "Starting the previously configured LiDAR provider for diagnostics; distance remains fail-closed without fresh validated data."
    if ! "${PROVIDER_SERVICE_MANAGER[@]}" restart uni-edu-lidar-provider.service; then
      echo "WARNING: The existing LiDAR provider could not be restarted; inspect its service logs." >&2
    fi
  else
    echo "No existing LiDAR provider service is available to start; sensor diagnostics will report it unavailable." >&2
  fi
fi

if [[ -f "$LIDAR_ENV_FILE" ]]; then
  ROS_RUNTIME="$(awk -F= '$1 == "G1_LIDAR_ROS_RUNTIME" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
  if [[ "$ROS_RUNTIME" == "host" && -f /opt/ros/humble/setup.bash ]]; then
    SLAM_WS="${G1_SLAM_WS:-$HOME/uni-edu-g1-slam-ws}"
    echo "Building the bundled G1 SLAM/Nav2 workspace."
    mkdir -p "$SLAM_WS/src"
    ln -sfn "$PROJECT_DIR/vendor/unitree-g1-slam-nav/src/g1_slam_bringup" \
      "$SLAM_WS/src/g1_slam_bringup"
    SLAM_SOURCE_SIGNATURE="$(
      find "$PROJECT_DIR/vendor/unitree-g1-slam-nav/src/g1_slam_bringup" -type f -print0 \
        | sort -z | xargs -0 -r sha256sum
      find "$PROJECT_DIR/backend/ros" -maxdepth 1 \
        \( -name 'g1_slam_runtime.launch.py' -o -name 'scan_restamper.py' -o -name 'odom_tf_broadcaster.py' \) \
        -type f -print0 | sort -z | xargs -0 -r sha256sum
    )"
    SLAM_SOURCE_SIGNATURE="$(printf '%s' "$SLAM_SOURCE_SIGNATURE" | sha256sum | awk '{print $1}')"
    SLAM_BUILD_MARKER="$SLAM_WS/.uni-edu-g1-slam.sha256"
    SLAM_BUILD_FAILED=0
    if [[ ! -f "$SLAM_WS/install/setup.bash" ||
          ! -f "$SLAM_BUILD_MARKER" ||
          "$(cat "$SLAM_BUILD_MARKER")" != "$SLAM_SOURCE_SIGNATURE" ]]; then
      if bash -c '
        set -e
        source /opt/ros/humble/setup.bash
        cd "$1"
        rosdep install --from-paths src --ignore-src -r -y 2>/dev/null || true
        colcon build --packages-select g1_slam_bringup
      ' bash "$SLAM_WS"; then
        printf '%s\n' "$SLAM_SOURCE_SIGNATURE" > "$SLAM_BUILD_MARKER"
      else
        echo "WARNING: The bundled G1 SLAM workspace build failed; navigation gateway setup was skipped." >&2
        SLAM_BUILD_FAILED=1
      fi
    else
      echo "G1 SLAM bringup source is unchanged; skipping colcon rebuild."
    fi
    if [[ "$SLAM_BUILD_FAILED" == "0" ]]; then
      NAV_TOKEN="$(awk -F= '$1 == "G1_NAV_BRIDGE_TOKEN" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
      cat > "$UNIT_DIR/uni-edu-navigation-gateway.service" <<EOF
[Unit]
Description=Uni EDU G1 Nav2 status and route gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=$LIDAR_ENV_FILE
Environment=G1_NAV_GATEWAY_TOKEN=$NAV_TOKEN
ExecStart=/bin/bash -lc 'source /opt/ros/humble/setup.bash && source $SLAM_WS/install/setup.bash && exec python3 $PROJECT_DIR/backend/ros/navigation_gateway.py'
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
      systemctl --user daemon-reload
      systemctl --user enable uni-edu-navigation-gateway.service
      if ! systemctl --user restart uni-edu-navigation-gateway.service; then
        echo "WARNING: The navigation gateway could not start; sensor setup remains available but navigation routes are unavailable." >&2
        journalctl --user -u uni-edu-navigation-gateway.service -n 30 --no-pager >&2 || true
      fi
    fi
  else
    echo "The navigation gateway is deferred for this ROS runtime. Run it only on a host ROS 2 Humble installation after the workspace is available."
  fi
fi

if [[ -f "$LIDAR_ENV_FILE" ]]; then
  ROS_RUNTIME="$(awk -F= '$1 == "G1_LIDAR_ROS_RUNTIME" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
  if [[ "$ROS_RUNTIME" == "host" && -f /opt/ros/humble/setup.bash ]]; then
    D435I_AUTO_START="$(awk -F= '$1 == "G1_D435I_AUTO_START" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
    SLAM_AUTO_START="$(awk -F= '$1 == "G1_SLAM_AUTO_START" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
    D435I_AUTO_START="${D435I_AUTO_START:-1}"
    SLAM_AUTO_START="${SLAM_AUTO_START:-1}"
    if [[ "$D435I_AUTO_START" == "1" ]] &&
       command -v ros2 >/dev/null 2>&1 &&
       bash -c 'source /opt/ros/humble/setup.bash && ros2 pkg prefix realsense2_camera' >/dev/null 2>&1; then
      cat > "$UNIT_DIR/uni-edu-d435i.service" <<EOF
[Unit]
Description=Uni EDU D435i RealSense ROS 2 camera
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/bin/bash -lc 'source /opt/ros/humble/setup.bash && exec ros2 launch realsense2_camera rs_launch.py camera_name:=camera enable_color:=true enable_depth:=true enable_gyro:=true enable_accel:=true unite_imu_method:=2'
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
      systemctl --user daemon-reload
      systemctl --user enable --now uni-edu-d435i.service
    elif [[ "$D435I_AUTO_START" == "1" ]]; then
      echo "WARNING: D435i auto-start was requested, but the ROS 2 RealSense wrapper is not installed or detectable." >&2
    fi

    if [[ "$SLAM_AUTO_START" == "1" ]]; then
      SLAM_POINTCLOUD_TOPIC="$(awk -F= '$1 == "G1_LIDAR_TOPIC" {sub(/^[^=]*=/, ""); print; exit}' "$LIDAR_ENV_FILE")"
      SLAM_POINTCLOUD_TOPIC="${SLAM_POINTCLOUD_TOPIC:-/mid360/livox/lidar}"
      SLAM_ODOM_TOPIC="/dog_odom"
      cat > "$UNIT_DIR/uni-edu-slam.service" <<EOF
[Unit]
Description=Uni EDU G1 SLAM Toolbox runtime
After=network-online.target uni-edu-lidar-provider.service uni-edu-d435i.service
Wants=network-online.target uni-edu-lidar-provider.service

[Service]
Type=simple
EnvironmentFile=$LIDAR_ENV_FILE
ExecStart=/bin/bash -lc 'source /opt/ros/humble/setup.bash && exec ros2 launch $PROJECT_DIR/backend/ros/g1_slam_runtime.launch.py pointcloud_topic:=${SLAM_POINTCLOUD_TOPIC} odom_topic:=${SLAM_ODOM_TOPIC}'
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
      systemctl --user daemon-reload
      systemctl --user enable --now uni-edu-slam.service

      SAVED_NAV2_MAP_YAML="${G1_NAV2_MAP_YAML:-}"
      if [[ -n "$SAVED_NAV2_MAP_YAML" && -r "$SAVED_NAV2_MAP_YAML" ]]; then
        cat > "$UNIT_DIR/uni-edu-nav2.service" <<EOF
[Unit]
Description=Uni EDU G1 Nav2 runtime
After=network-online.target uni-edu-slam.service
Wants=network-online.target uni-edu-slam.service

[Service]
Type=simple
ExecStart=/bin/bash -lc 'source /opt/ros/humble/setup.bash && exec ros2 launch nav2_bringup bringup_launch.py use_sim_time:=false map:=${SAVED_NAV2_MAP_YAML} params_file:=${PROJECT_DIR}/vendor/unitree-g1-slam-nav/src/g1_slam_bringup/config/nav2_params.yaml'
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
        systemctl --user daemon-reload
        systemctl --user enable --now uni-edu-nav2.service
      else
        echo "Nav2 navigation was not started because G1_NAV2_MAP_YAML is unset or the map file is unavailable."
      fi
    fi
  fi
fi

systemctl --user enable uni-edu-studio.service
if ! systemctl --user restart uni-edu-studio.service; then
  echo "WARNING: Uni EDU Studio service restart failed; checking readiness and collecting service logs." >&2
fi
APP_READY=0
for attempt in {1..15}; do
  if "$PYTHON" -c \
    'from urllib.request import ProxyHandler, build_opener; build_opener(ProxyHandler({})).open("http://127.0.0.1:5179/", timeout=1).read(1)' \
    >/dev/null 2>&1; then
    APP_READY=1
    break
  fi
  sleep 1
done
if [[ "$APP_READY" != "1" ]]; then
  echo "Uni EDU Studio did not serve its frontend on http://127.0.0.1:5179 after restart." >&2
  echo "Service status and recent logs:" >&2
  systemctl --user --no-pager -l status uni-edu-studio.service >&2 || true
  journalctl --user -u uni-edu-studio.service -n 40 --no-pager >&2 || true
  exit 1
fi
sudo loginctl enable-linger "$USER"

echo
echo "Uni EDU Studio is serving its frontend and will start automatically at boot."
echo "Open http://<this-computer-wifi-ip>:5179 on a device connected to the same Wi-Fi."
echo "Check service status with: systemctl --user status uni-edu-studio"
if [[ "$LIDAR_CONFIGURED" != "1" && "$LIDAR_PREVIOUSLY_INSTALLED" != "1" ]]; then
  echo "The app/backend is installed without LiDAR. SDK connection and supported non-conditional SDK commands remain available."
elif [[ "$LIDAR_CONFIGURED" != "1" && "$LIDAR_PREVIOUSLY_INSTALLED" == "1" ]]; then
  echo "The existing LiDAR services/configuration were preserved; the latest LiDAR setup retry did not complete."
fi
