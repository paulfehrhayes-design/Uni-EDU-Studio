#!/bin/bash
# Run Fast-LIVO2 in a Docker container (ROS2 Humble).
#
# Prerequisites:
#   1. Docker image built: bash scripts/run_fast_livo2.bash build
#   2. livox_ros_driver2 publishing /livox/lidar and /livox/imu (from host)
#   3. (Optional) realsense2_camera publishing /camera/color/image_raw
#
# Usage:
#   bash scripts/run_fast_livo2.bash             # LiDAR+IMU only
#   bash scripts/run_fast_livo2.bash camera       # LiDAR+IMU+Camera (full LIVO)
#   bash scripts/run_fast_livo2.bash bash         # Interactive shell
#   bash scripts/run_fast_livo2.bash build        # Build the Docker image only
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR/.."
CONFIG_DIR="$PROJECT_DIR/fast_livo2_config"
DDS_XML="$PROJECT_DIR/docker/fastdds_no_shm.xml"
IMAGE_NAME="fast_livo2_g1"

MODE="${1:-lidar}"

case "$MODE" in
  build)
    echo "[Fast-LIVO2] Building Docker image..."
    docker build \
      -f "$PROJECT_DIR/docker/Dockerfile.fast_livo2" \
      -t "$IMAGE_NAME" \
      "$PROJECT_DIR/docker"
    echo "[Fast-LIVO2] Build complete: $IMAGE_NAME"
    exit 0
    ;;
  bash|shell)
    CMD="bash"
    echo "[Fast-LIVO2] Starting interactive shell..."
    ;;
  camera|full|livo)
    if [[ "${G1_FAST_LIVO2_CAMERA_CALIBRATION_CONFIRMED:-0}" != "1" ]]; then
      echo "[Fast-LIVO2] Camera fusion is disabled until the D435i intrinsics and camera-to-LiDAR extrinsic have been physically calibrated and explicitly confirmed." >&2
      exit 1
    fi
    if grep -q 'TODO: Replace with actual calibration' \
      "$CONFIG_DIR/mid360_d435i_g1.yaml" "$CONFIG_DIR/camera_d435i_g1.yaml"; then
      echo "[Fast-LIVO2] Camera configuration still contains placeholder calibration values; refusing camera fusion." >&2
      exit 1
    fi
    if ! grep -Eq '^[[:space:]]*img_en:[[:space:]]*1[[:space:]]*$' \
      "$CONFIG_DIR/mid360_d435i_g1.yaml"; then
      echo "[Fast-LIVO2] Camera fusion remains disabled in the LiDAR-camera config; set img_en to 1 only after calibration." >&2
      exit 1
    fi
    CMD="ros2 run fast_livo fastlivo_mapping --ros-args --params-file /fast_livo2_ws/config_g1/mid360_d435i_g1.yaml --params-file /fast_livo2_ws/config_g1/camera_d435i_g1.yaml"
    echo "[Fast-LIVO2] Starting with LiDAR + IMU + Camera..."
    ;;
  lidar|run|*)
    CMD="ros2 run fast_livo fastlivo_mapping --ros-args --params-file /fast_livo2_ws/config_g1/mid360_lidar_only_g1.yaml --params-file /fast_livo2_ws/config_g1/camera_d435i_g1.yaml"
    echo "[Fast-LIVO2] Starting with LiDAR + IMU only..."
    ;;
esac

if [[ "$MODE" != "build" && "$MODE" != "bash" && "$MODE" != "shell" ]]; then
  CONFIG_ENV="${XDG_CONFIG_HOME:-$HOME/.config}/uni-edu-studio/lidar.env"
  SAVED_MAPPING_MODE=""
  if [[ -f "$CONFIG_ENV" ]]; then
    SAVED_MAPPING_MODE="$(awk -F= '$1 == "G1_MAPPING_MODE" {sub(/^[^=]*=/, ""); print; exit}' "$CONFIG_ENV")"
  fi
  MAPPING_MODE="${G1_MAPPING_MODE:-${SAVED_MAPPING_MODE:-robot_localization}}"
  if [[ "$MAPPING_MODE" != "fast_livo2" ]]; then
    echo "[Fast-LIVO2] Refusing to start: select G1_MAPPING_MODE=fast_livo2 first. Robot-published localization remains the default." >&2
    exit 1
  fi
  if [[ "${G1_FAST_LIVO2_LIDAR_IMU_CALIBRATION_CONFIRMED:-0}" != "1" ]]; then
    echo "[Fast-LIVO2] Refusing to start: confirm LiDAR-to-IMU calibration only after validating the installed sensor transform." >&2
    exit 1
  fi
  if ! docker image inspect "$IMAGE_NAME" >/dev/null 2>&1; then
    echo "[Fast-LIVO2] Docker image $IMAGE_NAME is not available; build it before selecting this mapping mode." >&2
    exit 1
  fi
  if ! ROS_TOPICS="$(
    docker run --rm --net=host --ipc=host \
      -e ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}" \
      -e FASTRTPS_DEFAULT_PROFILES_FILE=/config/fastdds_no_shm.xml \
      -v "$(realpath "$DDS_XML")":/config/fastdds_no_shm.xml:ro \
      "$IMAGE_NAME" ros2 topic list
  )"; then
    echo "[Fast-LIVO2] Could not inspect ROS topics; refusing to risk competing SLAM publishers." >&2
    exit 1
  fi
  for topic in /unitree/slam_mapping/odom /unitree/slam_relocation/odom /dog_odom /Odometry_loc /cloud_registered_1; do
    if grep -Fxq "$topic" <<<"$ROS_TOPICS"; then
      echo "[Fast-LIVO2] Refusing to start because robot-published localization is active on $topic. Stop that mapping source first." >&2
      exit 1
    fi
  done
fi

docker run --rm \
  --net=host \
  --ipc=host \
  -e ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}" \
  -e FASTRTPS_DEFAULT_PROFILES_FILE=/config/fastdds_no_shm.xml \
  -v "$(realpath "$CONFIG_DIR")":/fast_livo2_ws/config_g1:ro \
  -v "$(realpath "$DDS_XML")":/config/fastdds_no_shm.xml:ro \
  "$IMAGE_NAME" \
  $CMD
