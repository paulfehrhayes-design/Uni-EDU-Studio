#!/usr/bin/env bash
set -eo pipefail

ROS_DISTRO="${G1_LIDAR_ROS_DISTRO:-}"
if [[ "${G1_LIDAR_ROS_RUNTIME:-host}" != "host" ]]; then
  echo "The $ROS_DISTRO RealSense runtime is managed by its system container service." >&2
  exit 1
fi
if [[ "$ROS_DISTRO" != "humble" ]]; then
  echo "G1_LIDAR_ROS_DISTRO must be humble." >&2
  exit 1
fi

LIBREALSENSE_PREFIX="${G1_LIBREALSENSE_PREFIX:-$HOME/.local/uni-edu-studio/librealsense}"
REALSENSE_ROS_WS="${G1_REALSENSE_ROS_WS:-$HOME/uni-edu-realsense-ws}"
source "/opt/ros/$ROS_DISTRO/setup.bash"
source "$REALSENSE_ROS_WS/install/setup.bash"
export LD_LIBRARY_PATH="$LIBREALSENSE_PREFIX/lib:$LIBREALSENSE_PREFIX/lib/aarch64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

set -u
exec ros2 launch realsense2_camera rs_launch.py \
  camera_name:=camera \
  enable_color:=true \
  enable_depth:=true \
  enable_gyro:=true \
  enable_accel:=true \
  unite_imu_method:=2
