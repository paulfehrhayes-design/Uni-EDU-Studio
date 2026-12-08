#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/uni-edu-studio"
ENV_FILE="$CONFIG_DIR/lidar.env"
SLAM_WS="${G1_SLAM_WS:-$HOME/uni-edu-g1-slam-ws}"

echo "[G1 setup] Installing the application, sensor provider, Livox driver, and ROS runtime."
G1_SDK_ENV_DIR="${G1_SDK_ENV_DIR:-$HOME/venvs/g1-sdk}" \
INSTALL_G1_LIDAR=1 \
bash "$PROJECT_DIR/backend/install_g1_service.sh"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "[G1 setup] Sensor environment was not created; stopping." >&2
  exit 1
fi

python3 - "$ENV_FILE" <<'PY'
from pathlib import Path
import secrets
import sys

path = Path(sys.argv[1])
settings = {}
for line in path.read_text(encoding="utf-8").splitlines():
    if "=" in line:
        key, value = line.split("=", 1)
        settings[key] = value

settings.setdefault("G1_SENSOR_AUTO_CALIBRATION_PERSIST", "1")
settings.setdefault("G1_SENSOR_CALIBRATION_CACHE_PATH", str(
    Path.home() / ".config" / "uni-edu-studio" / "sensor-calibration.json"
))
settings.setdefault("G1_MAPPING_MODE", "robot_localization")
settings.setdefault("G1_NAV_EXECUTION_ENABLED", "0")
settings.setdefault("G1_NAV_LOCOMOTION_OWNER", "nav2_via_active_backend_controller")
settings.setdefault("G1_NAV_CONTROLLER_OWNERSHIP_CONFIRMED", "0")
settings.setdefault("G1_NAV_CMD_VEL_BRIDGE_VERIFIED", "0")

if not settings.get("G1_NAV_BRIDGE_TOKEN") or len(settings["G1_NAV_BRIDGE_TOKEN"]) < 24:
    settings["G1_NAV_BRIDGE_TOKEN"] = secrets.token_urlsafe(48)
settings["G1_NAV_BRIDGE_URL"] = "http://127.0.0.1:8282/g1-navigation"

path.write_text(
    "".join(f"{key}={value}\n" for key, value in sorted(settings.items())),
    encoding="utf-8",
)
PY

if [[ -f /opt/ros/humble/setup.bash ]]; then
  echo "[G1 setup] Building the bundled G1 SLAM bringup workspace."
  mkdir -p "$SLAM_WS/src"
  ln -sfn "$PROJECT_DIR/vendor/unitree-g1-slam-nav/src/g1_slam_bringup" \
    "$SLAM_WS/src/g1_slam_bringup"
  bash -c '
    set -e
    source /opt/ros/humble/setup.bash
    cd "$1"
    rosdep install --from-paths src --ignore-src -r -y 2>/dev/null || true
    colcon build --packages-select g1_slam_bringup
  ' bash "$SLAM_WS"

  UNIT_DIR="$HOME/.config/systemd/user"
  mkdir -p "$UNIT_DIR"
  NAV_TOKEN="$(python3 - "$ENV_FILE" <<'PY'
import sys
from pathlib import Path
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    if line.startswith("G1_NAV_BRIDGE_TOKEN="):
        print(line.split("=", 1)[1])
        break
PY
)"
  cat > "$UNIT_DIR/uni-edu-navigation-gateway.service" <<EOF
[Unit]
Description=Uni EDU G1 Nav2 status and route gateway
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=$ENV_FILE
Environment=G1_NAV_GATEWAY_TOKEN=$NAV_TOKEN
ExecStart=/bin/bash -lc 'source /opt/ros/humble/setup.bash && source $SLAM_WS/install/setup.bash && exec python3 $PROJECT_DIR/backend/ros/navigation_gateway.py'
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

  systemctl --user daemon-reload
  systemctl --user enable uni-edu-navigation-gateway.service
  systemctl --user restart uni-edu-navigation-gateway.service
else
  echo "[G1 setup] ROS 2 Humble host packages are not available; Nav2 gateway service was not started."
fi

if systemctl --user cat uni-edu-studio.service >/dev/null 2>&1; then
  systemctl --user restart uni-edu-studio.service
fi

echo
echo "[G1 setup] Software setup is complete."
echo "Automatic model-derived LiDAR stability persistence is enabled."
echo "Mapping mode: robot_localization"
echo "Physical navigation execution is still OFF."
echo
echo "Next: start the robot's commissioned localization/SLAM, configure e-stop and"
echo "robot-health topics, verify TF/maps in the app, then enable motion only after"
echo "onsite safety commissioning."
