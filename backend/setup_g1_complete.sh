#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/uni-edu-studio"
ENV_FILE="$CONFIG_DIR/lidar.env"
SLAM_WS="${G1_SLAM_WS:-$HOME/uni-edu-g1-slam-ws}"

echo "[G1 setup] Delegating to the primary application installer."
G1_SDK_ENV_DIR="${G1_SDK_ENV_DIR:-$HOME/venvs/g1-sdk}" \
INSTALL_G1_LIDAR=1 \
bash "$PROJECT_DIR/backend/install_g1_service.sh"

echo
echo "[G1 setup] Software setup is complete."
echo "Automatic model-derived LiDAR stability persistence is enabled."
echo "Mapping mode: robot_localization"
echo "Physical navigation execution is still OFF."
echo
echo "Next: start the robot's commissioned localization/SLAM, configure e-stop and"
echo "robot-health topics, verify TF/maps in the app, then enable motion only after"
echo "onsite safety commissioning."
