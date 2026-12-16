#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROS_WS="${G1_LIDAR_ROS_WS:-$HOME/uni-edu-lidar-ws}"
STATE_WS="${G1_LIDAR_STATE_WS:-$HOME/uni-edu-g1-state-ws}"
REALSENSE_WS="${G1_REALSENSE_ROS_WS:-$HOME/uni-edu-realsense-ws}"
LIBREALSENSE_PREFIX="${G1_LIBREALSENSE_PREFIX:-$HOME/.local/uni-edu-studio/librealsense}"
REALSENSE_BUILD_ROOT="${G1_REALSENSE_BUILD_ROOT:-$HOME/.cache/uni-edu-studio/realsense-build}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/uni-edu-studio"
CONFIG_FILE="$CONFIG_DIR/MID360_config.json"
ENV_FILE="$CONFIG_DIR/lidar.env"
INSTALL_MARKER="$CONFIG_DIR/lidar-installed"
USER_UNIT_DIR="$HOME/.config/systemd/user"

source_fingerprint() {
  find "$1" -type f -print0 \
    | sort -z | xargs -0 -r sha256sum | sha256sum | awk '{print $1}'
}

mkdir -p "$CONFIG_DIR"

if [[ ! -r /etc/os-release ]]; then
  echo "Cannot identify the host operating system; stopping without installing ROS." >&2
  exit 1
fi
source /etc/os-release
if [[ "${ID:-}" != "ubuntu" ]]; then
  echo "Automatic LiDAR setup supports Ubuntu 20.04 or 22.04. Detected ${PRETTY_NAME:-unknown}." >&2
  exit 1
fi
case "${VERSION_ID:-}" in
  20.04) ROS_DISTRO_REQUIRED="humble"; ROS_RUNTIME="container" ;;
  22.04) ROS_DISTRO_REQUIRED="humble"; ROS_RUNTIME="host"; ROS_UBUNTU_CODENAME="jammy" ;;
  *)
    echo "Automatic LiDAR setup supports Ubuntu 20.04 with ROS 2 Humble in a container, or Ubuntu 22.04 with ROS 2 Humble. Detected ${PRETTY_NAME:-unknown}." >&2
    exit 1
    ;;
esac
if [[ -n "${G1_LIDAR_ROS_DISTRO:-}" && "$G1_LIDAR_ROS_DISTRO" != "$ROS_DISTRO_REQUIRED" ]]; then
  echo "Ubuntu ${VERSION_ID} is configured for ROS 2 ${ROS_DISTRO_REQUIRED^} using runtime '$ROS_RUNTIME', not ${G1_LIDAR_ROS_DISTRO}." >&2
  exit 1
fi
echo "Configuring ROS 2 ${ROS_DISTRO_REQUIRED^} for Ubuntu ${VERSION_ID} using the $ROS_RUNTIME runtime."
if [[ "$ROS_RUNTIME" == "container" ]]; then
  if [[ "$PROJECT_DIR$CONFIG_FILE$ENV_FILE" =~ [[:space:]] ]]; then
    echo "Container setup requires project and configuration paths without whitespace." >&2
    exit 1
  fi
fi
ARCH="$(dpkg --print-architecture)"
if [[ "$ARCH" != "amd64" && "$ARCH" != "arm64" ]]; then
  echo "Unsupported Ubuntu architecture for this installer: $ARCH" >&2
  exit 1
fi
G1_D435I_AUTO_START="${G1_D435I_AUTO_START:-1}"
if [[ -z "${G1_ROS_BUILD_JOBS:-}" ]]; then
  ONLINE_CPUS="$(nproc)"
  TOTAL_MEMORY_KIB="$(awk '$1 == "MemTotal:" {print $2; exit}' /proc/meminfo)"
  if [[ "$ONLINE_CPUS" =~ ^[1-9][0-9]*$ &&
        "$TOTAL_MEMORY_KIB" =~ ^[1-9][0-9]*$ ]]; then
    MEMORY_JOBS=$((TOTAL_MEMORY_KIB / (3 * 1024 * 1024)))
    if (( MEMORY_JOBS < 1 )); then
      MEMORY_JOBS=1
    fi
    G1_ROS_BUILD_JOBS="$ONLINE_CPUS"
    if (( G1_ROS_BUILD_JOBS > MEMORY_JOBS )); then
      G1_ROS_BUILD_JOBS="$MEMORY_JOBS"
    fi
    if (( G1_ROS_BUILD_JOBS > 4 )); then
      G1_ROS_BUILD_JOBS=4
    fi
  else
    echo "Could not detect CPU and available memory for ROS build sizing; using 2 parallel jobs." >&2
    G1_ROS_BUILD_JOBS=2
  fi
fi
if [[ ! "$G1_ROS_BUILD_JOBS" =~ ^([1-9]|[1-5][0-9]|6[0-4])$ ]]; then
  echo "G1_ROS_BUILD_JOBS must be an integer from 1 through 64." >&2
  exit 1
fi
export CMAKE_BUILD_PARALLEL_LEVEL="$G1_ROS_BUILD_JOBS"
echo "Using $G1_ROS_BUILD_JOBS parallel ROS build jobs; override with G1_ROS_BUILD_JOBS."
if [[ "$G1_D435I_AUTO_START" == "1" ]]; then
  REALSENSE_UDEV_RULE="/etc/udev/rules.d/99-uni-edu-realsense.rules"
  if ! sudo cmp -s "$PROJECT_DIR/backend/ros/udev/99-uni-edu-realsense.rules" "$REALSENSE_UDEV_RULE"; then
    echo "Installing host udev permissions for the Intel RealSense D435i (8086:0b3a)."
    sudo install -D -m 644 \
      "$PROJECT_DIR/backend/ros/udev/99-uni-edu-realsense.rules" \
      "$REALSENSE_UDEV_RULE"
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=usb \
      --attr-match=idVendor=8086 --attr-match=idProduct=0b3a
    sudo udevadm settle
  else
    echo "RealSense D435i udev permissions are already configured."
  fi
fi

SAVED_HOST_IP=""
SAVED_DEVICE_IP=""
SAVED_BASE_FRAME=""
SAVED_FRONT_EXTENT=""
SAVED_REAR_EXTENT=""
SAVED_HALF_WIDTH=""
SAVED_LIDAR_TOPIC=""
SAVED_SENSOR_FRAME=""
SAVED_MOUNT_CONFIRMED=""
SAVED_SENSOR_ID=""
SAVED_EXTRA_POINTCLOUD_SOURCES_JSON=""
SAVED_CAMERA_TOPICS_JSON=""
SAVED_PUBLISH_FREQ=""
if [[ -f "$ENV_FILE" ]]; then
  SAVED_HOST_IP="$(awk -F= '$1 == "G1_LIDAR_HOST_IP" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_DEVICE_IP="$(awk -F= '$1 == "G1_LIDAR_DEVICE_IP" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_BASE_FRAME="$(awk -F= '$1 == "G1_DISTANCE_BASE_FRAME" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_FRONT_EXTENT="$(awk -F= '$1 == "G1_DISTANCE_FOOTPRINT_FRONT_M" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_REAR_EXTENT="$(awk -F= '$1 == "G1_DISTANCE_FOOTPRINT_REAR_M" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_HALF_WIDTH="$(awk -F= '$1 == "G1_DISTANCE_FOOTPRINT_HALF_WIDTH_M" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_LIDAR_TOPIC="$(awk -F= '$1 == "G1_LIDAR_TOPIC" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_SENSOR_FRAME="$(awk -F= '$1 == "G1_DISTANCE_FRAME_ID" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_MOUNT_CONFIRMED="$(awk -F= '$1 == "G1_LIDAR_MOUNT_CONFIRMED" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_SENSOR_ID="$(awk -F= '$1 == "G1_DISTANCE_SENSOR_ID" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_EXTRA_POINTCLOUD_SOURCES_JSON="$(awk -F= '$1 == "G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_CAMERA_TOPICS_JSON="$(awk -F= '$1 == "G1_CAMERA_TOPICS_JSON" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
  SAVED_PUBLISH_FREQ="$(awk -F= '$1 == "G1_LIDAR_PUBLISH_FREQ" {sub(/^[^=]*=/, ""); print; exit}' "$ENV_FILE")"
fi
DISCOVERY_STATUS=0
if DISCOVERY_JSON="$(python3 "$PROJECT_DIR/backend/sensor_discovery.py")"; then
  :
else
  DISCOVERY_STATUS=$?
fi
if [[ -z "$DISCOVERY_JSON" ]]; then
  echo "Sensor discovery failed before producing diagnostics." >&2
  exit 1
fi
discovery_value() {
  printf '%s' "$DISCOVERY_JSON" | python3 -c '
import json
import sys

value = json.load(sys.stdin)
for key in sys.argv[1].split("."):
    value = value.get(key) if isinstance(value, dict) else None
if isinstance(value, bool):
    print("1" if value else "0")
elif value is not None:
    print(value)
' "$1"
}
CONNECTION_METHOD="$(discovery_value connection.method)"
CONNECTION_REASON="$(discovery_value connection.reason)"
DRIVER_REQUIRED="$(discovery_value connection.driver_required)"
DISCOVERED_TOPIC="$(discovery_value connection.topic)"
DISCOVERED_FRAME="$(discovery_value connection.frame_id)"
DISCOVERED_SENSOR_ID="$(discovery_value connection.sensor_id)"
DISCOVERED_READY="$(discovery_value connection.ready)"
DISCOVERED_METHOD="$(discovery_value connection.method)"
G1_LIDAR_HOST_IP="${G1_LIDAR_HOST_IP:-${SAVED_HOST_IP:-$(discovery_value network.host_ip)}}"
G1_LIDAR_DEVICE_IP="${G1_LIDAR_DEVICE_IP:-${SAVED_DEVICE_IP:-$(discovery_value network.device_ip)}}"
if [[ -z "${G1_LIDAR_TOPIC:-}" ]]; then
  if [[ ( "$DISCOVERED_READY" == "1" || "$DISCOVERED_METHOD" == "existing_ros_pointcloud_unverified" ) &&
        -n "$DISCOVERED_TOPIC" ]]; then
    G1_LIDAR_TOPIC="$DISCOVERED_TOPIC"
  else
    G1_LIDAR_TOPIC="${SAVED_LIDAR_TOPIC:-$DISCOVERED_TOPIC}"
  fi
fi
G1_DISTANCE_SENSOR_ID="${G1_DISTANCE_SENSOR_ID:-${DISCOVERED_SENSOR_ID:-${SAVED_SENSOR_ID:-mid360-front}}}"
G1_LIDAR_LOWSTATE_TOPIC="${G1_LIDAR_LOWSTATE_TOPIC:-/lowstate}"
G1_POSE_CAPTURE_ODOMETRY_TOPICS="${G1_POSE_CAPTURE_ODOMETRY_TOPICS:-/unitree/slam_mapping/odom,/unitree/slam_relocation/odom,/dog_odom}"
G1_LIDAR_MOUNT_CONFIRMED="${G1_LIDAR_MOUNT_CONFIRMED:-${SAVED_MOUNT_CONFIRMED:-0}}"
G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON="${G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON:-${SAVED_EXTRA_POINTCLOUD_SOURCES_JSON:-[]}}"
CAMERA_DISCOVERY_JSON="$(PYTHONPATH="$PROJECT_DIR/backend" python3 -c 'import json; from camera_discovery import discover_camera_sources; print(json.dumps(discover_camera_sources()))' 2>/dev/null || printf '{}')"
DISCOVERED_CAMERA_TOPICS_JSON="$(printf '%s' "$CAMERA_DISCOVERY_JSON" | python3 -c '
import json
import sys

report = json.load(sys.stdin)
topics = []
for source in report.get("sources", {}).values():
  for topic in source.get("image_topics", []):
    if topic.get("fresh") and topic.get("frame_id") and topic.get("type") == "sensor_msgs/msg/Image":
      topics.append({"topic": topic["name"], "frame_id": topic["frame_id"]})
print(json.dumps(topics[:8], separators=(",", ":")))
')"
G1_CAMERA_TOPICS_JSON="${G1_CAMERA_TOPICS_JSON:-${SAVED_CAMERA_TOPICS_JSON:-$DISCOVERED_CAMERA_TOPICS_JSON}}"
G1_LIDAR_PUBLISH_FREQ="${G1_LIDAR_PUBLISH_FREQ:-${SAVED_PUBLISH_FREQ:-20.0}}"
G1_MAPPING_MODE="${G1_MAPPING_MODE:-robot_localization}"
G1_SLAM_AUTO_START="${G1_SLAM_AUTO_START:-1}"
if [[ ( -z "$G1_CAMERA_TOPICS_JSON" || "$G1_CAMERA_TOPICS_JSON" == "[]" ) &&
      "$G1_D435I_AUTO_START" == "1" ]]; then
  G1_CAMERA_TOPICS_JSON='[
    {"topic":"/camera/camera/color/image_raw","frame_id":"camera_color_optical_frame"},
    {"topic":"/camera/camera/depth/image_rect_raw","frame_id":"camera_depth_optical_frame"}
  ]'
fi
if [[ "$G1_MAPPING_MODE" != "robot_localization" && "$G1_MAPPING_MODE" != "fast_livo2" ]]; then
  echo "G1_MAPPING_MODE must be robot_localization or fast_livo2." >&2
  exit 1
fi
CALIBRATION_MODEL_JSON="$(
  PYTHONPATH="$PROJECT_DIR/backend" python3 -c \
    'import json; from sensor_calibration import automatic_calibration_model; print(json.dumps(automatic_calibration_model()))'
)"
model_value() {
  printf '%s' "$CALIBRATION_MODEL_JSON" | python3 -c '
import json
import sys

value = json.load(sys.stdin)
for key in sys.argv[1].split("."):
    value = value.get(key) if isinstance(value, dict) else None
if value is None:
    raise SystemExit("Automatic G1 calibration model is missing " + sys.argv[1])
print(value)
' "$1"
}
MODEL_SENSOR_FRAME="$(model_value mount.sensor_frame)"
MODEL_ROOT_FRAME="$(model_value root_frame)"
if [[ -n "${G1_DISTANCE_BASE_FRAME:-}" ]]; then
  :
elif [[ -n "$SAVED_BASE_FRAME" && "$SAVED_BASE_FRAME" != "base_link" ]]; then
  G1_DISTANCE_BASE_FRAME="$SAVED_BASE_FRAME"
else
  G1_DISTANCE_BASE_FRAME="$MODEL_ROOT_FRAME"
  if [[ "$SAVED_BASE_FRAME" == "base_link" ]]; then
    echo "Migrating the unsupported saved base_link distance frame to the supported model root $MODEL_ROOT_FRAME."
  fi
fi
if [[ "$G1_DISTANCE_BASE_FRAME" != "$MODEL_ROOT_FRAME" ]]; then
  echo "G1_DISTANCE_BASE_FRAME must be the supported G1 model root '$MODEL_ROOT_FRAME' for footprint-relative distance readings." >&2
  exit 1
fi
if [[ "$CONNECTION_METHOD" == "direct_livox" ]]; then
  G1_DISTANCE_FRAME_ID="${G1_DISTANCE_FRAME_ID:-$MODEL_SENSOR_FRAME}"
else
  G1_DISTANCE_FRAME_ID="${G1_DISTANCE_FRAME_ID:-${DISCOVERED_FRAME:-${SAVED_SENSOR_FRAME:-$MODEL_SENSOR_FRAME}}}"
fi
if [[ -z "${G1_LIDAR_MODEL_MOUNT_ALIAS:-}" ]]; then
  G1_LIDAR_MODEL_MOUNT_ALIAS=0
  if [[ "$G1_LIDAR_TOPIC" == "/utlidar/cloud_livox_mid360" &&
        "$G1_DISTANCE_FRAME_ID" == "livox_frame" &&
        "$CONNECTION_METHOD" != "direct_livox" ]]; then
    G1_LIDAR_MODEL_MOUNT_ALIAS=1
  fi
fi
AXIS_CONFIRMED="${G1_LIDAR_AXIS_CONFIRMED:-0}"
CALIBRATION_CONFIRMED="${G1_DISTANCE_CALIBRATION_CONFIRMED:-0}"
FRONT_EXTENT_M="$(model_value footprint.front)"
REAR_EXTENT_M="$(model_value footprint.rear)"
HALF_WIDTH_M="$(model_value footprint.half_width)"

echo "Sensor discovery method: $CONNECTION_METHOD"
echo "Sensor discovery: $CONNECTION_REASON"
python3 - "$DISCOVERY_JSON" <<'PY'
import json
import sys

report = json.loads(sys.argv[1])
for diagnostic in report["diagnostics"]:
    print("Discovery diagnostic: {}".format(diagnostic), file=sys.stderr)
for topic in report["ros"]["pointclouds"]:
    state = "fresh" if topic["fresh"] else "unavailable"
    print(
        "PointCloud2 {}: topic={}, type={}, frame={}, age_ms={}, diagnostic={}".format(
            state,
            topic["name"],
            topic["type"],
            topic["frame_id"],
            topic["age_ms"],
            topic["error"],
        )
    )
PY

if [[ "$CONNECTION_METHOD" != "direct_livox" &&
      "$CONNECTION_METHOD" != "existing_ros_pointcloud" &&
      "$CONNECTION_METHOD" != "existing_ros_pointcloud_unverified" &&
      "$CONNECTION_METHOD" != "unitree_ros_pointcloud" &&
      "$CONNECTION_METHOD" != "existing_driver" ]]; then
  echo "LiDAR setup stopped: $CONNECTION_REASON" >&2
  if [[ "$DISCOVERY_STATUS" != "0" ]]; then
    echo "Run backend/sensor_discovery.py for full diagnostics." >&2
  fi
  exit 1
fi
if [[ "$CONNECTION_METHOD" == "existing_driver" &&
      ( -z "$G1_LIDAR_TOPIC" || -z "$G1_DISTANCE_FRAME_ID" ) ]]; then
  echo "An existing driver is active, but its saved PointCloud2 topic/frame are unavailable. No second driver will be started." >&2
  exit 1
fi
if [[ "$CONNECTION_METHOD" == "direct_livox" ]]; then
  if [[ -z "$G1_LIDAR_HOST_IP" || -z "$G1_LIDAR_DEVICE_IP" ]]; then
    echo "Direct Livox setup requires verified host and device addresses. Set G1_LIDAR_HOST_IP and G1_LIDAR_DEVICE_IP; defaults will not be guessed." >&2
    exit 1
  fi
  if [[ "$ROS_RUNTIME" == "host" && -e "$ROS_WS" && ! -f "$ROS_WS/.uni-edu-lidar-workspace" ]]; then
    if [[ -n "$(find "$ROS_WS" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ]]; then
      echo "Refusing to use non-empty ROS workspace without this installer's ownership marker: $ROS_WS" >&2
      echo "Set G1_LIDAR_ROS_WS to a new, dedicated workspace directory." >&2
      exit 1
    fi
  fi
  if [[ "$ROS_RUNTIME" == "host" ]]; then
    mkdir -p "$ROS_WS/src"
    touch "$ROS_WS/.uni-edu-lidar-workspace"
    if [[ -n "$(find "$ROS_WS/src" -mindepth 1 -maxdepth 1 ! -name livox_ros_driver2 -print -quit)" ]]; then
      echo "The dedicated LiDAR workspace contains another ROS package; refusing to let the Livox build script clear its build/install directories." >&2
      exit 1
    fi
  fi
elif [[ -z "$G1_LIDAR_TOPIC" || -z "$G1_DISTANCE_FRAME_ID" ]]; then
  echo "A compatible existing LiDAR stream was detected, but its topic or frame is not available. No duplicate Livox driver will be started." >&2
  exit 1
fi

if [[ ! "$G1_LIDAR_TOPIC" =~ ^/[A-Za-z0-9_/-]+$ ]]; then
  echo "Discovered/configured LiDAR topic is not a valid fully qualified ROS topic name." >&2
  exit 1
fi
for address in "$G1_LIDAR_HOST_IP" "$G1_LIDAR_DEVICE_IP"; do
  if [[ -n "$address" ]] &&
     ! python3 -c 'import ipaddress, sys; ipaddress.IPv4Address(sys.argv[1])' "$address" >/dev/null 2>&1; then
    echo "Configured sensor-network addresses must be valid IPv4 addresses." >&2
    exit 1
  fi
done
if [[ ! "$G1_DISTANCE_FRAME_ID" =~ ^[A-Za-z][A-Za-z0-9_/]*$ ]]; then
  echo "Discovered/configured LiDAR frame ID is not a valid ROS frame name." >&2
  exit 1
fi
if [[ ! "$G1_LIDAR_LOWSTATE_TOPIC" =~ ^/[A-Za-z][A-Za-z0-9_/]*$ ]]; then
  echo "G1_LIDAR_LOWSTATE_TOPIC must be a fully qualified ROS topic name." >&2
  exit 1
fi
if [[ -n "$G1_DISTANCE_BASE_FRAME" && ! "$G1_DISTANCE_BASE_FRAME" =~ ^[A-Za-z][A-Za-z0-9_/]*$ ]]; then
  echo "Configured robot base frame is not a valid ROS frame name." >&2
  exit 1
fi
if [[ ! "$G1_DISTANCE_SENSOR_ID" =~ ^[A-Za-z0-9_.:-]+$ ]]; then
  echo "Configured sensor ID contains invalid characters." >&2
  exit 1
fi
ROS_INTERFACE="${G1_LIDAR_ROS_INTERFACE:-${UNITREE_INTERFACE:-eth0}}"
if [[ ! "$ROS_INTERFACE" =~ ^[A-Za-z0-9_.:-]{1,15}$ ]]; then
  echo "G1_LIDAR_ROS_INTERFACE must be a valid network interface name." >&2
  exit 1
fi
ROS_INTERFACE_JSON="$(ip -j -4 address show dev "$ROS_INTERFACE" up)" || {
  echo "Could not inspect configured ROS network interface '$ROS_INTERFACE'." >&2
  exit 1
}
ROS_INTERFACE_IP="$(
  python3 - "$ROS_INTERFACE_JSON" "$G1_LIDAR_HOST_IP" "$ROS_INTERFACE" <<'PY'
import ipaddress
import json
import sys

try:
    interfaces = json.loads(sys.argv[1])
except (TypeError, ValueError) as error:
    raise SystemExit("Could not parse configured ROS interface addresses: {}".format(error))
preferred = sys.argv[2].strip()
addresses = []
for interface in interfaces:
    for item in interface.get("addr_info", []):
        if item.get("family") != "inet" or item.get("scope") != "global":
            continue
        try:
            address = ipaddress.IPv4Address(item.get("local", ""))
        except ipaddress.AddressValueError:
            continue
        if not (address.is_loopback or address.is_link_local or address.is_unspecified):
            addresses.append(str(address))
if preferred:
    if preferred not in addresses:
        raise SystemExit(
            "Configured G1_LIDAR_HOST_IP is not assigned to ROS interface {}.".format(
                sys.argv[3]
            )
        )
    print(preferred)
elif addresses:
    print(addresses[0])
else:
    raise SystemExit("ROS interface has no usable global IPv4 address.")
PY
)" || {
  echo "Set G1_LIDAR_ROS_INTERFACE to the wired robot/DDS interface; ROS must not fall back to Wi-Fi." >&2
  exit 1
}
FASTDDS_PROFILE_FILE="$CONFIG_DIR/fastdds_profile.xml"
python3 "$PROJECT_DIR/backend/ros/fastdds_profile.py" \
  "$ROS_INTERFACE_IP" "$FASTDDS_PROFILE_FILE"
chmod 600 "$FASTDDS_PROFILE_FILE"
G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON="$(
  PYTHONPATH="$PROJECT_DIR/backend" python3 - \
    "$G1_LIDAR_TOPIC" "$G1_DISTANCE_SENSOR_ID" "$G1_DISTANCE_FRAME_ID" \
    "$G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON" <<'PY'
import json
import sys

from ros_lidar_provider import parse_pointcloud_source_specs

sources = parse_pointcloud_source_specs(*sys.argv[1:])
print(json.dumps(sources[1:], separators=(",", ":")))
PY
)"
G1_CAMERA_TOPICS_JSON="$(
  PYTHONPATH="$PROJECT_DIR/backend" python3 - "$G1_CAMERA_TOPICS_JSON" <<'PY'
import json
import sys

from ros_lidar_provider import parse_camera_source_specs

print(json.dumps(parse_camera_source_specs(sys.argv[1]), separators=(",", ":")))
PY
)"
if [[ "$AXIS_CONFIRMED" != "0" && "$AXIS_CONFIRMED" != "1" ]] ||
   [[ "$CALIBRATION_CONFIRMED" != "0" && "$CALIBRATION_CONFIRMED" != "1" ]] ||
   [[ "$G1_LIDAR_MOUNT_CONFIRMED" != "0" && "$G1_LIDAR_MOUNT_CONFIRMED" != "1" ]]; then
  echo "Calibration and physical mount confirmation settings must be either 0 or 1." >&2
  exit 1
fi
for value in "$FRONT_EXTENT_M" "$REAR_EXTENT_M" "$HALF_WIDTH_M"; do
  if [[ -n "$value" ]] &&
     ! python3 -c 'import math, sys; value = float(sys.argv[1]); sys.exit(0 if math.isfinite(value) and value > 0 else 1)' "$value" >/dev/null 2>&1; then
    echo "Configured footprint dimensions must be finite positive meters." >&2
    exit 1
  fi
done
if [[ "$CALIBRATION_CONFIRMED" == "1" ]]; then
  if [[ "$AXIS_CONFIRMED" != "1" || -z "$G1_DISTANCE_BASE_FRAME" ]]; then
    echo "Distance calibration cannot be enabled without confirmed axis alignment and an explicit base frame." >&2
    exit 1
  fi
  for value in "$FRONT_EXTENT_M" "$REAR_EXTENT_M" "$HALF_WIDTH_M"; do
    if ! python3 -c 'import math, sys; value = float(sys.argv[1]); sys.exit(0 if math.isfinite(value) and value > 0 else 1)' "$value" >/dev/null 2>&1; then
      echo "Confirmed distance calibration requires saved or explicit positive footprint dimensions in meters; no measurements are guessed." >&2
      exit 1
    fi
  done
fi
if ! python3 -c 'import math, sys; value = float(sys.argv[1]); sys.exit(0 if math.isfinite(value) and 0.5 <= value <= 100 else 1)' "$G1_LIDAR_PUBLISH_FREQ" >/dev/null 2>&1; then
  echo "G1_LIDAR_PUBLISH_FREQ must be a finite value between 0.5 and 100 Hz." >&2
  exit 1
fi
if [[ "$ROS_RUNTIME" == "container" && "$DRIVER_REQUIRED" == "1" &&
      "$PROJECT_DIR$CONFIG_FILE$ENV_FILE" =~ [[:space:]] ]]; then
  echo "Container setup requires project and configuration paths without whitespace." >&2
  exit 1
fi

if [[ "$ROS_RUNTIME" == "container" ]]; then
  if ! command -v docker >/dev/null 2>&1; then
    echo "Installing Ubuntu's Docker engine package. This requires sudo and does not change the JetPack image."
    sudo apt-get update
    sudo apt-get install -y docker.io
  fi
  sudo systemctl enable --now docker
  if ! sudo docker info >/dev/null 2>&1; then
    echo "Docker is installed but its daemon is unavailable." >&2
    exit 1
  fi
  if ! sudo docker buildx version >/dev/null 2>&1; then
    echo "Docker Buildx is required for the cached ROS image build; checking configured apt sources."
    sudo apt-get update
    BUILDX_PACKAGE=""
    for candidate in docker-buildx-plugin docker-buildx; do
      if apt-cache show "$candidate" 2>/dev/null | grep -q '^Package:'; then
        BUILDX_PACKAGE="$candidate"
        break
      fi
    done
    if [[ -z "$BUILDX_PACKAGE" ]]; then
      echo "Docker Buildx is missing and no Buildx package is available from the configured apt sources." >&2
      echo "Install the Docker Buildx CLI plugin from a trusted package source, then rerun this installer." >&2
      exit 1
    fi
    sudo apt-get install -y "$BUILDX_PACKAGE"
    if ! sudo docker buildx version >/dev/null 2>&1; then
      echo "Installed $BUILDX_PACKAGE, but Docker Buildx is still unavailable." >&2
      exit 1
    fi
  fi
  DOCKER_ROOT="$(sudo docker info --format '{{.DockerRootDir}}')"
  AVAILABLE_BYTES="$(df -PB1 "$DOCKER_ROOT" | awk 'NR == 2 {print $4}')"
  if [[ ! "$AVAILABLE_BYTES" =~ ^[0-9]+$ ]] || (( AVAILABLE_BYTES < 8589934592 )); then
    echo "At least 8 GiB of free space is required on Docker's storage filesystem at $DOCKER_ROOT." >&2
    exit 1
  fi
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    echo "Building the ROS 2 Humble runtime and required Livox driver; the first build may take several minutes."
  else
    echo "Building the lightweight ROS 2 Humble sensor runtime; reusing the detected ROS point-cloud source without building a Livox driver."
  fi
  ROS_PACKAGE_REFRESH=0
  if [[ "${G1_REFRESH_ROS_PACKAGES:-0}" == "1" ]]; then
    ROS_PACKAGE_REFRESH="$(date -u +%s)"
    echo "Refreshing ROS package versions as requested by G1_REFRESH_ROS_PACKAGES=1."
  else
    echo "Reusing cached ROS package layer; changed source files or a newer base image will still rebuild their affected layers."
  fi
  sudo env DOCKER_BUILDKIT=1 docker build --pull \
    --build-arg "G1_ROS_BUILD_JOBS=$G1_ROS_BUILD_JOBS" \
    --build-arg "INSTALL_LIVOX_DRIVER=$DRIVER_REQUIRED" \
    --build-arg "INSTALL_REALSENSE=$G1_D435I_AUTO_START" \
    --build-arg "ROS_PACKAGE_REFRESH=$ROS_PACKAGE_REFRESH" \
    -t uni-edu-lidar-humble:local \
    -f "$PROJECT_DIR/backend/ros/docker/Dockerfile" "$PROJECT_DIR"
else
  HOST_ROS_BOOTSTRAP=0
  if [[ ! -f "/opt/ros/$ROS_DISTRO_REQUIRED/setup.bash" ]]; then
    echo "Installing ROS 2 ${ROS_DISTRO_REQUIRED^} on Ubuntu ${VERSION_ID}. This uses apt and requires sudo."
    HOST_ROS_BOOTSTRAP=1
    sudo apt-get update
    sudo apt-get install -y software-properties-common curl
    sudo add-apt-repository -y universe
    sudo curl -fsSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
      -o /usr/share/keyrings/ros-archive-keyring.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu $ROS_UBUNTU_CODENAME main" \
      | sudo tee /etc/apt/sources.list.d/ros2.list >/dev/null
    sudo apt-get update
  fi
  HOST_ROS_PACKAGES=(
    "ros-${ROS_DISTRO_REQUIRED}-ros-base"
    "ros-${ROS_DISTRO_REQUIRED}-rmw-cyclonedds-cpp"
    "ros-${ROS_DISTRO_REQUIRED}-navigation2"
    "ros-${ROS_DISTRO_REQUIRED}-nav2-bringup"
    "ros-${ROS_DISTRO_REQUIRED}-nav2-map-server"
    "ros-${ROS_DISTRO_REQUIRED}-slam-toolbox"
    "ros-${ROS_DISTRO_REQUIRED}-realsense2-camera"
    "ros-${ROS_DISTRO_REQUIRED}-realsense2-camera-msgs"
    "ros-${ROS_DISTRO_REQUIRED}-realsense2-description"
    "ros-${ROS_DISTRO_REQUIRED}-pointcloud-to-laserscan"
    "ros-${ROS_DISTRO_REQUIRED}-sensor-msgs-py"
    "ros-${ROS_DISTRO_REQUIRED}-robot-state-publisher"
    "ros-${ROS_DISTRO_REQUIRED}-rosidl-default-generators"
    "ros-${ROS_DISTRO_REQUIRED}-rosidl-generator-dds-idl"
    "ros-${ROS_DISTRO_REQUIRED}-std-msgs"
    "ros-${ROS_DISTRO_REQUIRED}-tf2-ros"
    python3-colcon-common-extensions git cmake build-essential rsync
    libusb-1.0-0-dev libudev-dev pkg-config
  )
  MISSING_HOST_PACKAGES=()
  for package in "${HOST_ROS_PACKAGES[@]}"; do
    if ! dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null | grep -qx installed; then
      MISSING_HOST_PACKAGES+=("$package")
    fi
  done
  if [[ "$HOST_ROS_BOOTSTRAP" == "1" ||
        "${#MISSING_HOST_PACKAGES[@]}" -gt 0 ||
        "${G1_REFRESH_ROS_PACKAGES:-0}" == "1" ]]; then
    if [[ "$HOST_ROS_BOOTSTRAP" != "1" ]]; then
      sudo apt-get update
    fi
    sudo apt-get install -y "${HOST_ROS_PACKAGES[@]}"
  else
    echo "ROS packages are unchanged and installed; skipping apt update/install. Set G1_REFRESH_ROS_PACKAGES=1 to check for package updates."
  fi

  if [[ "$G1_D435I_AUTO_START" == "1" ]]; then
    REALSENSE_SOURCE_SIGNATURE="$(
      find "$PROJECT_DIR/vendor/librealsense" "$PROJECT_DIR/vendor/realsense-ros" \
        -type f -print0 | sort -z | xargs -0 -r sha256sum | sha256sum | awk '{print $1}'
    )"
    REALSENSE_BUILD_MARKER="$CONFIG_DIR/realsense-${REALSENSE_SOURCE_SIGNATURE}.built"
    if [[ ! -f "$REALSENSE_BUILD_MARKER" ||
          ! -f "$REALSENSE_WS/install/setup.bash" ||
          ! -d "$LIBREALSENSE_PREFIX" ]]; then
      echo "Building vendored librealsense and the ROS 2 camera wrapper; the first build may take several minutes."
      G1_LIDAR_ROS_DISTRO="$ROS_DISTRO_REQUIRED" \
        G1_LIBREALSENSE_PREFIX="$LIBREALSENSE_PREFIX" \
        G1_REALSENSE_ROS_WS="$REALSENSE_WS" \
        G1_REALSENSE_BUILD_ROOT="$REALSENSE_BUILD_ROOT" \
        LIBREALSENSE_SOURCE_DIR="$PROJECT_DIR/vendor/librealsense" \
        REALSENSE_ROS_SOURCE_DIR="$PROJECT_DIR/vendor/realsense-ros" \
        bash "$PROJECT_DIR/backend/build_realsense_sources.sh"
      touch "$REALSENSE_BUILD_MARKER"
    else
      echo "Vendored librealsense and the ROS 2 camera wrapper are already built for the current source."
    fi
  fi

  mkdir -p "$STATE_WS"
  STATE_SOURCE_SIGNATURE="$(
    find "$PROJECT_DIR/backend/ros/unitree_hg" -type f -print0 \
      | sort -z | xargs -0 -r sha256sum | sha256sum | awk '{print $1}'
  )"
  STATE_BUILD_MARKER="$STATE_WS/.uni-edu-unitree-hg.sha256"
  if [[ ! -f "$STATE_WS/install/setup.bash" ||
        ! -f "$STATE_BUILD_MARKER" ||
        "$(cat "$STATE_BUILD_MARKER")" != "$STATE_SOURCE_SIGNATURE" ]]; then
    (
      set +u
      source "/opt/ros/$ROS_DISTRO_REQUIRED/setup.bash"
      set -u
      cd "$STATE_WS"
      colcon build --base-paths "$PROJECT_DIR/backend/ros/unitree_hg" \
        --packages-select unitree_hg
    )
    printf '%s\n' "$STATE_SOURCE_SIGNATURE" > "$STATE_BUILD_MARKER"
  else
    echo "Unitree ROS message package is unchanged; skipping colcon rebuild."
  fi

  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    LIVOX_SDK_SOURCE="$PROJECT_DIR/vendor/Livox-SDK2"
    LIVOX_SDK_REVISION="$(source_fingerprint "$LIVOX_SDK_SOURCE")"
    LIVOX_SDK_MARKER="$CONFIG_DIR/livox-sdk2-${LIVOX_SDK_REVISION}.installed"
    LIVOX_SDK_BUILD_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/uni-edu-studio/livox-sdk2/$LIVOX_SDK_REVISION"
    if [[ ! -f "$LIVOX_SDK_MARKER" ]] ||
       ! ldconfig -p | grep -q 'liblivox_lidar_sdk_shared'; then
      cmake -S "$LIVOX_SDK_SOURCE" -B "$LIVOX_SDK_BUILD_DIR"
      cmake --build "$LIVOX_SDK_BUILD_DIR" --parallel "${CMAKE_BUILD_PARALLEL_LEVEL:-2}"
      sudo cmake --install "$LIVOX_SDK_BUILD_DIR"
      sudo ldconfig
      touch "$LIVOX_SDK_MARKER"
    else
      echo "Vendored Livox SDK2 source is already installed; skipping rebuild."
    fi

    LIVOX_DRIVER_SOURCE="$PROJECT_DIR/vendor/livox_ros_driver2"
    LIVOX_DRIVER_DEST="$ROS_WS/src/livox_ros_driver2"
    LIVOX_DRIVER_REVISION="$(source_fingerprint "$LIVOX_DRIVER_SOURCE")"
    if [[ -d "$LIVOX_DRIVER_DEST/.git" ]]; then
      DRIVER_UNTRACKED="$(
        git -C "$LIVOX_DRIVER_DEST" status --porcelain --untracked-files=all \
          | grep -vE '^\?\? package\.xml$' || true
      )"
      if ! git -C "$LIVOX_DRIVER_DEST" diff --quiet || [[ -n "$DRIVER_UNTRACKED" ]]; then
        echo "The existing Livox workspace has local changes; preserving it rather than replacing it with vendored source." >&2
        exit 1
      fi
    elif [[ -d "$LIVOX_DRIVER_DEST" &&
            ! -f "$ROS_WS/.uni-edu-livox-vendor-source" &&
            -n "$(find "$LIVOX_DRIVER_DEST" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
      echo "The existing Livox package directory is not marked as installer-managed; refusing to overwrite it." >&2
      exit 1
    fi
    mkdir -p "$LIVOX_DRIVER_DEST"
    rsync -a --delete --exclude=.git "$LIVOX_DRIVER_SOURCE/" "$LIVOX_DRIVER_DEST/"
    printf '%s\n' "$LIVOX_DRIVER_REVISION" > "$ROS_WS/.uni-edu-livox-vendor-source"
    LIVOX_DRIVER_MARKER="$ROS_WS/.uni-edu-livox-driver-${LIVOX_DRIVER_REVISION}.built"
    if [[ ! -f "$ROS_WS/install/setup.bash" ||
          ! -f "$LIVOX_DRIVER_MARKER" ]]; then
      (
        set +u
        source "/opt/ros/$ROS_DISTRO_REQUIRED/setup.bash"
        set -u
        cd "$LIVOX_DRIVER_DEST"
        bash ./build.sh humble
      )
      touch "$LIVOX_DRIVER_MARKER"
    else
      echo "Vendored Livox ROS driver source is already built; skipping rebuild."
    fi
  fi
fi

mkdir -p "$CONFIG_DIR" "$USER_UNIT_DIR"
chmod 700 "$CONFIG_DIR"
if [[ "$DRIVER_REQUIRED" == "1" ]]; then
  if [[ ! -f "$CONFIG_FILE" ]]; then
    if [[ "$ROS_RUNTIME" == "container" ]]; then
      CONFIG_TEMP="$CONFIG_FILE.tmp.$$"
      if ! sudo docker run --rm uni-edu-lidar-humble:local \
        cat /opt/livox_ws/src/livox_ros_driver2/config/MID360_config.json > "$CONFIG_TEMP"; then
        rm -f "$CONFIG_TEMP"
        exit 1
      fi
      mv "$CONFIG_TEMP" "$CONFIG_FILE"
    else
      cp "$ROS_WS/src/livox_ros_driver2/config/MID360_config.json" "$CONFIG_FILE"
    fi
  fi
  G1_LIDAR_HOST_IP="$G1_LIDAR_HOST_IP" G1_LIDAR_DEVICE_IP="$G1_LIDAR_DEVICE_IP" \
    CONFIG_FILE="$CONFIG_FILE" python3 - <<'PY'
import json
import os
from pathlib import Path

path = Path(os.environ["CONFIG_FILE"])
config = json.loads(path.read_text(encoding="utf-8"))
host = os.environ["G1_LIDAR_HOST_IP"]
device = os.environ["G1_LIDAR_DEVICE_IP"]
lidar = config["MID360"]
lidar["lidar_net_info"] = {
    "cmd_data_port": 56100,
    "push_msg_port": 56200,
    "point_data_port": 56300,
    "imu_data_port": 56400,
    "log_data_port": 56500,
}
host_info = config["MID360"]["host_net_info"]
for field in ("cmd_data_ip", "push_msg_ip", "point_data_ip", "imu_data_ip"):
    host_info[field] = host
host_info.update({
    "cmd_data_port": 56101,
    "push_msg_port": 56201,
    "point_data_port": 56301,
    "imu_data_port": 56401,
    "log_data_ip": "",
    "log_data_port": 56501,
})
config["lidar_configs"][0]["ip"] = device
config["lidar_configs"][0]["pcl_data_type"] = 1
config["lidar_configs"][0]["pattern_mode"] = 0
config["lidar_configs"][0]["extrinsic_parameter"] = {
    "roll": 0.0,
    "pitch": 0.0,
    "yaw": 0.0,
    "x": 0.0,
    "y": 0.0,
    "z": 0.0,
}
path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
PY
  chmod 600 "$CONFIG_FILE"
fi

TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
SENSOR_URDF_PATH="$CONFIG_DIR/g1_23dof.urdf.txt"
SENSOR_GEOMETRY_PATH="$CONFIG_DIR/g1_23dof.xml"
install -m 600 "$PROJECT_DIR/g1_23dof.urdf.txt" "$SENSOR_URDF_PATH"
install -m 600 "$PROJECT_DIR/backend/static/g1/g1_23dof.xml" "$SENSOR_GEOMETRY_PATH"
umask 077
cat > "$ENV_FILE" <<EOF
G1_DISTANCE_PROVIDER_URL=http://127.0.0.1:8181/distance/front
G1_DISTANCE_REAR_PROVIDER_URL=http://127.0.0.1:8181/distance/rear
G1_LIDAR_AXIS_CONFIRMED=$AXIS_CONFIRMED
G1_DISTANCE_CALIBRATION_CONFIRMED=$CALIBRATION_CONFIRMED
G1_DISTANCE_PROVIDER_TOKEN=$TOKEN
G1_DISTANCE_SENSOR_ID=$G1_DISTANCE_SENSOR_ID
G1_DISTANCE_FRAME_ID=$G1_DISTANCE_FRAME_ID
G1_LIDAR_MODEL_MOUNT_ALIAS=$G1_LIDAR_MODEL_MOUNT_ALIAS
G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON=$G1_DISTANCE_EXTRA_POINTCLOUD_SOURCES_JSON
G1_CAMERA_TOPICS_JSON=$G1_CAMERA_TOPICS_JSON
G1_DISTANCE_BASE_FRAME=$G1_DISTANCE_BASE_FRAME
G1_LIDAR_MOUNT_CONFIRMED=$G1_LIDAR_MOUNT_CONFIRMED
G1_LIDAR_LOWSTATE_TOPIC=$G1_LIDAR_LOWSTATE_TOPIC
G1_POSE_CAPTURE_ODOMETRY_TOPICS=$G1_POSE_CAPTURE_ODOMETRY_TOPICS
G1_DISTANCE_FOOTPRINT_FRONT_M=$FRONT_EXTENT_M
G1_DISTANCE_FOOTPRINT_REAR_M=$REAR_EXTENT_M
G1_DISTANCE_FOOTPRINT_HALF_WIDTH_M=$HALF_WIDTH_M
G1_SENSOR_URDF_PATH=$SENSOR_URDF_PATH
G1_SENSOR_GEOMETRY_PATH=$SENSOR_GEOMETRY_PATH
G1_SENSOR_AUTO_CALIBRATION_PERSIST=1
G1_SENSOR_CALIBRATION_CACHE_PATH=$CONFIG_DIR/sensor-calibration.json
G1_NAV_BRIDGE_URL=http://127.0.0.1:8282/g1-navigation
G1_NAV_BRIDGE_TOKEN=$TOKEN
G1_NAV_EXECUTION_ENABLED=0
G1_NAV_LOCOMOTION_OWNER=nav2_via_active_backend_controller
G1_NAV_CONTROLLER_OWNERSHIP_CONFIRMED=0
G1_NAV_CMD_VEL_BRIDGE_VERIFIED=0
G1_LIDAR_TOPIC=$G1_LIDAR_TOPIC
G1_LIDAR_CONFIG_PATH=$CONFIG_FILE
G1_LIDAR_ROS_WS=$ROS_WS
G1_LIDAR_STATE_WS=$STATE_WS
G1_REALSENSE_ROS_WS=$REALSENSE_WS
G1_LIBREALSENSE_PREFIX=$LIBREALSENSE_PREFIX
G1_LIDAR_ROS_DISTRO=$ROS_DISTRO_REQUIRED
G1_LIDAR_ROS_RUNTIME=$ROS_RUNTIME
G1_LIDAR_DRIVER_REQUIRED=$DRIVER_REQUIRED
G1_LIDAR_CONNECTION_METHOD=$CONNECTION_METHOD
G1_LIDAR_HOST_IP=$G1_LIDAR_HOST_IP
G1_LIDAR_DEVICE_IP=$G1_LIDAR_DEVICE_IP
G1_LIDAR_PUBLISH_FREQ=$G1_LIDAR_PUBLISH_FREQ
G1_MAPPING_MODE=$G1_MAPPING_MODE
G1_D435I_AUTO_START=$G1_D435I_AUTO_START
G1_SLAM_AUTO_START=$G1_SLAM_AUTO_START
G1_DISTANCE_PROVIDER_PORT=8181
G1_LIDAR_FORWARD_HALF_ANGLE_DEGREES=15
G1_LIDAR_MINIMUM_HEIGHT_M=-0.5
G1_LIDAR_MAXIMUM_HEIGHT_M=1.5
G1_LIDAR_ROS_INTERFACE=$ROS_INTERFACE
G1_LIDAR_ROS_INTERFACE_IP=$ROS_INTERFACE_IP
FASTDDS_DEFAULT_PROFILES_FILE=$(
  if [[ "$ROS_RUNTIME" == "container" ]]; then
    printf '/config/fastdds_profile.xml'
  else
    printf '%s' "$FASTDDS_PROFILE_FILE"
  fi
)
FASTRTPS_DEFAULT_PROFILES_FILE=$(
  if [[ "$ROS_RUNTIME" == "container" ]]; then
    printf '/config/fastdds_profile.xml'
  else
    printf '%s' "$FASTDDS_PROFILE_FILE"
  fi
)
EOF
chmod 600 "$ENV_FILE"

if [[ "$ROS_RUNTIME" == "container" ]]; then
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    for service in uni-edu-lidar-driver.service uni-edu-lidar-provider.service; do
      if [[ -f "$USER_UNIT_DIR/$service" ]]; then
        if systemctl --user is-active --quiet "$service"; then
          systemctl --user stop "$service"
        fi
        if systemctl --user is-enabled --quiet "$service"; then
          systemctl --user disable "$service"
        fi
      fi
    done
    systemctl --user daemon-reload
    sudo tee /etc/systemd/system/uni-edu-lidar-driver.service >/dev/null <<EOF
[Unit]
Description=Uni EDU MID-360 ROS 2 Humble container
After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
  ExecStart=/usr/bin/docker run --rm --name uni-edu-lidar-driver --network host --env-file $ENV_FILE -v $CONFIG_FILE:/config/MID360_config.json:ro -v $FASTDDS_PROFILE_FILE:/config/fastdds_profile.xml:ro uni-edu-lidar-humble:local ros2 launch /opt/uni-edu/ros/mid360_launch.py config_path:=/config/MID360_config.json frame_id:=$G1_DISTANCE_FRAME_ID pointcloud_topic:=$G1_LIDAR_TOPIC publish_freq:=$G1_LIDAR_PUBLISH_FREQ
ExecStop=/usr/bin/docker stop --time 10 uni-edu-lidar-driver
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  fi
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    PROVIDER_DEPENDENCIES="After=network-online.target docker.service uni-edu-lidar-driver.service
Wants=network-online.target
Requires=docker.service uni-edu-lidar-driver.service"
  else
    PROVIDER_DEPENDENCIES="After=network-online.target docker.service
Wants=network-online.target
Requires=docker.service"
  fi
  CAMERA_USB_ARGS=""
  CAMERA_DEVICE_ARGS=""
  if [[ "$G1_D435I_AUTO_START" == "1" && -d /dev/bus/usb ]]; then
    CAMERA_USB_ARGS="--device-cgroup-rule='c 189:* rmw' --device-cgroup-rule='c 81:* rmw' -v /dev/bus/usb:/dev/bus/usb"
    for camera_device in /dev/video* /dev/hidraw*; do
      if [[ -c "$camera_device" ]]; then
        CAMERA_DEVICE_ARGS+=" --device=$camera_device:$camera_device:rw"
      fi
    done
    if [[ -z "$CAMERA_DEVICE_ARGS" ]]; then
      echo "WARNING: No /dev/video* or /dev/hidraw* camera nodes are present; the container may not be able to use the D435i." >&2
    else
      echo "Passing host camera device nodes to the ROS container:$CAMERA_DEVICE_ARGS"
    fi
  elif [[ "$G1_D435I_AUTO_START" == "1" ]]; then
    echo "WARNING: /dev/bus/usb is unavailable; the container cannot access USB RealSense cameras." >&2
  fi
  sudo tee /etc/systemd/system/uni-edu-lidar-provider.service >/dev/null <<EOF
[Unit]
Description=Uni EDU read-only MID-360 distance provider container
$PROVIDER_DEPENDENCIES

[Service]
Type=simple
ExecStart=/usr/bin/docker run --rm --name uni-edu-lidar-provider --network host --env-file $ENV_FILE --env G1_D435I_AUTO_START=0 -v $FASTDDS_PROFILE_FILE:/config/fastdds_profile.xml:ro --env G1_SENSOR_URDF_PATH=/opt/uni-edu/g1_23dof.urdf.txt --env G1_SENSOR_GEOMETRY_PATH=/opt/uni-edu/g1_23dof.xml uni-edu-lidar-humble:local ros2 launch /opt/uni-edu/ros/g1_sensor_runtime.launch.py
ExecStop=/usr/bin/docker stop --time 10 uni-edu-lidar-provider
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  if [[ "$G1_D435I_AUTO_START" == "1" ]]; then
    sudo tee /etc/systemd/system/uni-edu-d435i.service >/dev/null <<EOF
[Unit]
Description=Uni EDU D435i RealSense ROS 2 container
After=network-online.target docker.service uni-edu-lidar-provider.service
Wants=network-online.target
Requires=docker.service

[Service]
Type=simple
ExecStart=/usr/bin/docker run --rm --name uni-edu-d435i --network host $CAMERA_USB_ARGS$CAMERA_DEVICE_ARGS --env-file $ENV_FILE -v $FASTDDS_PROFILE_FILE:/config/fastdds_profile.xml:ro uni-edu-lidar-humble:local ros2 launch realsense2_camera rs_launch.py camera_name:=camera enable_color:=true enable_depth:=true enable_gyro:=true enable_accel:=true unite_imu_method:=2
ExecStop=/usr/bin/docker stop --time 10 uni-edu-d435i
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
  elif [[ -f /etc/systemd/system/uni-edu-d435i.service ]]; then
    if sudo systemctl is-active --quiet uni-edu-d435i.service; then
      sudo systemctl stop uni-edu-d435i.service
    fi
    if sudo systemctl is-enabled --quiet uni-edu-d435i.service; then
      sudo systemctl disable uni-edu-d435i.service
    fi
    sudo rm -f /etc/systemd/system/uni-edu-d435i.service
  fi
  sudo systemctl daemon-reload
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    sudo systemctl enable uni-edu-lidar-driver.service
    sudo systemctl restart uni-edu-lidar-driver.service
  else
    echo "Reusing the detected ROS point-cloud source; no Livox driver service will be started."
  fi
  sudo systemctl enable uni-edu-lidar-provider.service
  sudo systemctl restart uni-edu-lidar-provider.service
  if [[ "$G1_D435I_AUTO_START" == "1" ]]; then
    sudo systemctl enable uni-edu-d435i.service
    sudo systemctl restart uni-edu-d435i.service
  fi
else
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    for service in uni-edu-lidar-driver.service uni-edu-lidar-provider.service; do
      if [[ -f "/etc/systemd/system/$service" ]]; then
        if sudo systemctl is-active --quiet "$service"; then
          sudo systemctl stop "$service"
        fi
        if sudo systemctl is-enabled --quiet "$service"; then
          sudo systemctl disable "$service"
        fi
      fi
    done
    sudo systemctl daemon-reload
    cat > "$USER_UNIT_DIR/uni-edu-lidar-driver.service" <<EOF
[Unit]
Description=Uni EDU MID-360 ROS 2 driver
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$PROJECT_DIR/backend/run_lidar_driver.sh
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
  fi
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    PROVIDER_DEPENDENCIES="Requires=uni-edu-lidar-driver.service
After=uni-edu-lidar-driver.service"
  else
    PROVIDER_DEPENDENCIES="After=network-online.target"
  fi
  cat > "$USER_UNIT_DIR/uni-edu-lidar-provider.service" <<EOF
[Unit]
Description=Uni EDU read-only MID-360 distance provider
$PROVIDER_DEPENDENCIES

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$PROJECT_DIR/backend/run_lidar_provider.sh
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
  if [[ "$G1_D435I_AUTO_START" == "1" ]]; then
    cat > "$USER_UNIT_DIR/uni-edu-d435i.service" <<EOF
[Unit]
Description=Uni EDU D435i RealSense ROS 2 camera
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$PROJECT_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$PROJECT_DIR/backend/run_realsense_camera.sh
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
  elif [[ -f "$USER_UNIT_DIR/uni-edu-d435i.service" ]]; then
    if systemctl --user is-active --quiet uni-edu-d435i.service; then
      systemctl --user stop uni-edu-d435i.service
    fi
    if systemctl --user is-enabled --quiet uni-edu-d435i.service; then
      systemctl --user disable uni-edu-d435i.service
    fi
    rm -f "$USER_UNIT_DIR/uni-edu-d435i.service"
  fi
  systemctl --user daemon-reload
  if [[ "$DRIVER_REQUIRED" == "1" ]]; then
    systemctl --user enable uni-edu-lidar-driver.service
    systemctl --user restart uni-edu-lidar-driver.service
  fi
  systemctl --user enable uni-edu-lidar-provider.service
  systemctl --user restart uni-edu-lidar-provider.service
  if [[ "$G1_D435I_AUTO_START" == "1" ]]; then
    systemctl --user enable uni-edu-d435i.service
    systemctl --user restart uni-edu-d435i.service
  fi
fi

touch "$INSTALL_MARKER"
chmod 600 "$INSTALL_MARKER"
if [[ "$DRIVER_REQUIRED" == "1" ]]; then
  echo "Direct MID-360 Livox driver is configured using ROS 2 $ROS_DISTRO_REQUIRED ($ROS_RUNTIME)."
else
  echo "Using the detected existing ROS point-cloud source; no Livox driver was installed or started."
fi
if [[ "$AXIS_CONFIRMED" == "1" && "$CALIBRATION_CONFIRMED" == "1" ]]; then
  echo "The read-only G1 sensor provider is running; physical distance conditions are enabled only with verified calibration evidence."
else
  echo "The read-only G1 sensor provider is running for diagnostics and camera/telemetry relay; physical distance conditions remain disabled until axis alignment, base transform, and metric footprint calibration are explicitly verified."
fi
if [[ "$G1_LIDAR_MOUNT_CONFIRMED" != "1" ]]; then
  echo "MID-360 mount is not physically confirmed; distance readings use the nominal G1 model mount and are labeled model-derived until checked on hardware."
fi
if [[ "$DRIVER_REQUIRED" == "1" ]]; then
  echo "The configured network was validated, but hardware presence still needs on-device verification. Review $CONFIG_FILE."
fi
echo "The installer enables sensor data only; it does not install or start a ROS locomotion bridge."
