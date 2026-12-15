#!/usr/bin/env bash
set -eo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROS_DISTRO="${G1_LIDAR_ROS_DISTRO:-humble}"
LIBREALSENSE_SOURCE_DIR="${LIBREALSENSE_SOURCE_DIR:-$PROJECT_DIR/vendor/librealsense}"
REALSENSE_ROS_SOURCE_DIR="${REALSENSE_ROS_SOURCE_DIR:-$PROJECT_DIR/vendor/realsense-ros}"
LIBREALSENSE_PREFIX="${G1_LIBREALSENSE_PREFIX:-$HOME/.local/uni-edu-studio/librealsense}"
REALSENSE_ROS_WS="${G1_REALSENSE_ROS_WS:-$HOME/uni-edu-realsense-ws}"
REALSENSE_BUILD_ROOT="${G1_REALSENSE_BUILD_ROOT:-$REALSENSE_ROS_WS/build}"
ROS_SETUP="/opt/ros/$ROS_DISTRO/setup.bash"

if [[ ! -f "$ROS_SETUP" ]]; then
  echo "ROS 2 $ROS_DISTRO setup was not found at $ROS_SETUP." >&2
  exit 1
fi
if [[ ! -f "$LIBREALSENSE_SOURCE_DIR/CMakeLists.txt" ||
      ! -f "$LIBREALSENSE_SOURCE_DIR/LICENSE" ||
      ! -f "$REALSENSE_ROS_SOURCE_DIR/realsense2_camera/package.xml" ]]; then
  echo "Vendored librealsense or realsense-ros source is incomplete." >&2
  exit 1
fi

mkdir -p "$LIBREALSENSE_PREFIX" "$REALSENSE_ROS_WS" "$REALSENSE_BUILD_ROOT/librealsense"
set +u
source "$ROS_SETUP"
set -u

export CMAKE_PREFIX_PATH="$LIBREALSENSE_PREFIX${CMAKE_PREFIX_PATH:+:$CMAKE_PREFIX_PATH}"
export LD_LIBRARY_PATH="$LIBREALSENSE_PREFIX/lib:$LIBREALSENSE_PREFIX/lib/aarch64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

cmake -S "$LIBREALSENSE_SOURCE_DIR" -B "$REALSENSE_BUILD_ROOT/librealsense" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$LIBREALSENSE_PREFIX" \
  -DCMAKE_INSTALL_LIBDIR=lib \
  -DBUILD_SHARED_LIBS=ON \
  -DBUILD_EXAMPLES=OFF \
  -DBUILD_GRAPHICAL_EXAMPLES=OFF \
  -DBUILD_UNIT_TESTS=OFF \
  -DBUILD_TOOLS=OFF \
  -DBUILD_PYTHON_BINDINGS=OFF \
  -DBUILD_WITH_DDS=OFF \
  -DFORCE_RSUSB_BACKEND=ON
cmake --build "$REALSENSE_BUILD_ROOT/librealsense" --parallel "${CMAKE_BUILD_PARALLEL_LEVEL:-2}"
cmake --install "$REALSENSE_BUILD_ROOT/librealsense"

colcon --log-base "$REALSENSE_ROS_WS/log" build \
  --base-paths "$REALSENSE_ROS_SOURCE_DIR" \
  --build-base "$REALSENSE_ROS_WS/build" \
  --install-base "$REALSENSE_ROS_WS/install" \
  --merge-install \
  --parallel-workers "${CMAKE_BUILD_PARALLEL_LEVEL:-2}" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release

if [[ ! -f "$REALSENSE_ROS_WS/install/share/realsense2_camera/package.xml" ]] ||
   ! find "$LIBREALSENSE_PREFIX" -name 'librealsense2.so.*' -print -quit | grep -q .; then
  echo "Vendored RealSense build completed without the expected runtime files." >&2
  exit 1
fi
