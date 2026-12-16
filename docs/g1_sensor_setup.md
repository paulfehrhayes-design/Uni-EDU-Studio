# G1 sensors, previews, and calibration

This guide covers the MID-360 LiDAR, the D435i and other ROS camera topics, sensor previews, and the mapping source used by Uni-EDU-Studio. The primary installer configures ROS communication, the application relay, stable sensor-candidate caching, and the local Nav2 gateway. It cannot physically calibrate or validate a robot without measurements from that robot.

## 1. Install the application sensor services

Run this on the G1's onboard computer, from the Uni-EDU-Studio checkout:

```bash
G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

The primary setup command above already includes the complete onboard software setup.
The older wrapper remains available for compatibility, but it now delegates to the
same primary installer:

```bash
G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" bash backend/setup_g1_complete.sh
```

This command installs the app and sensors, enables stable model-derived LiDAR calibration caching, builds the bundled G1 SLAM bringup workspace, and starts a read-only Nav2 gateway on loopback. It does not enable physical movement. Mapping remains in `robot_localization` mode and both the app backend and gateway keep execution switches off until commissioned with fresh map, TF, e-stop, and robot-health evidence.

The installer supports Ubuntu 22.04 with ROS 2 Humble on the host, or Ubuntu 20.04 with its Humble sensor runtime in the supplied container. It installs/enables the ROS services, starts the read-only sensor provider even when distance calibration is pending, and configures the app to use robot-published localization by default.

The first ROS container build must download the Humble/Jammy runtime and sensor packages. Routine installer runs use Docker's cached layers and BuildKit apt caches, while `--pull` checks for an updated base image. A changed Dockerfile, bundled ROS source, or base image rebuilds the affected layers; unchanged ROS apt packages are not repeatedly downloaded or reinstalled. To explicitly refresh available ROS apt package versions, use `G1_REFRESH_ROS_PACKAGES=1` with the normal installer command. The same flag makes host installs refresh apt metadata and install/upgrade the configured packages. The container builds Livox SDK/driver only when a direct driver is required, and builds the vendored librealsense SDK and ROS wrapper when D435i auto-start is enabled. Docker excludes other vendor projects and frontend files from the build context while including the sensor source trees listed in [vendor/README.md](../vendor/README.md). Container installs require Docker Buildx; the installer attempts to install `docker-buildx-plugin` or `docker-buildx` from configured apt sources if missing, then stops with an explicit error if neither is available.

### What makes the installer take time

`backend/install_g1_service.sh` is a deployment/setup command, not the normal way to launch the already-installed app. It checks SDK imports, installs/checks Python and frontend dependencies, builds the hosted frontend when its source signature changed, rewrites and restarts the backend service, and verifies its local HTTP readiness (up to 15 one-second attempts). With `INSTALL_G1_LIDAR=1`, it also runs ROS/sensor discovery, configures and restarts the sensor services, and performs runtime-specific ROS setup. Re-running it therefore does real setup and service restarts even when no source build is needed.

The longest work is usually the first build or a cache-invalidating change: the Ubuntu 20.04 path builds/pulls the Humble Docker image and, by default, compiles the vendored RealSense SDK/wrapper and (when discovery requires a direct MID-360 driver) the Livox SDK/driver. The Ubuntu 22.04 host path may install ROS packages and compile the RealSense sources; it also builds the managed Unitree ROS message package and, from the primary installer, the bundled SLAM workspace when their source signatures or build markers are missing or changed. Docker build layers now keep the expensive RealSense build reusable when only Unitree ROS messages or Livox sources change. A cold build still needs that camera compilation when D435i auto-start is enabled; do not disable it merely to shorten setup if this installation is expected to provide the managed camera.

The installer selects up to four native ROS build jobs based on online CPU count and total RAM (roughly one job per 3 GiB); this stable choice keeps Docker's build cache reusable across installer runs. To override it, set `G1_ROS_BUILD_JOBS`, for example `G1_ROS_BUILD_JOBS=4` on a suitable multi-core computer. Higher values trade more memory for faster compilation; an out-of-memory build fails rather than reducing installed features.

There is also bounded but potentially noticeable discovery work before the build: the installer probes ROS topic lists and reads candidate message headers sequentially. Each topic sample has a 1.5-second limit, and topic-list commands have a 10-second limit; absent or non-publishing candidate topics can consume those limits. Camera discovery performs its own topic scan. This is most apparent when the ROS graph exposes many matching but inactive topics. The repository has no target-computer timing data, so exact per-stage elapsed times depend on network access, CPU/storage, cache state, ROS graph, and sensor publishers.

For safe repeat deployments, run the installer after checkout/configuration changes rather than as the everyday app-launch action; leave the ROS/Docker and source-build caches intact; and omit `G1_REFRESH_ROS_PACKAGES=1` unless a package refresh is intended. On later boots, the installed user service starts the backend automatically (the installer enables lingering); check it with `systemctl --user status uni-edu-studio` and its journal rather than rerunning setup. To manually start the installed app without repeating setup, use `systemctl --user start uni-edu-studio.service`. Keep the normal `--pull` behavior: removing it can avoid a base-image registry check, but can also leave a stale base image and defer security fixes. During a setup run, note Docker's `CACHED` versus rebuilt steps and the installer messages identifying native builds to distinguish cold-build/network time from discovery and service-start time.

When a saved LiDAR topic has no fresh messages, discovery checks its ROS publisher count before deciding to reuse it. If there are no publishers and the saved MID-360 host/device addresses are valid on the configured wired interface, setup switches to the direct Livox driver instead of leaving an inactive topic configured. If a publisher is present or its count cannot be read, setup does not start a second driver; inspect that publisher and its ROS logs. Network addresses are never guessed.

Full install/deployment command (not needed for everyday app startup):

```bash
G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

Only when you explicitly want to check and install newer ROS apt package versions:

```bash
G1_REFRESH_ROS_PACKAGES=1 G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

The ROS image needs `backend/static/g1/g1_23dof.xml` for its bundled geometry fallback; `.dockerignore` excludes the rest of `backend/static` while explicitly retaining that model. If an install reports that this file is missing from the build context, update the application checkout before rerunning the installer.

The LiDAR network interface must be connected to the G1 network. The MID-360 factory address is `192.168.123.120`; the host address must be on the same subnet. Check the actual interface and route before installing:

```bash
ip -br address
ip route get 192.168.123.120
ping -c 3 192.168.123.120
```

If automatic discovery cannot identify the host address, rerun with the actual address on the interface connected to the robot:

```bash
G1_LIDAR_HOST_IP=192.168.123.123 G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

Replace `192.168.123.123` with the address reported on the target computer; do not copy the example blindly. The installer writes the Livox ports from the Unitree guide (LiDAR ports 56100–56500 and host ports 56101–56501), uses `pcl_data_type: 1`, and sets driver-side extrinsics to zero. The application applies one TF/model transform; a second 180-degree driver transform would risk rotating the cloud twice. The vendor config's `roll: 180` is not treated as verified physical calibration. Confirm the actual mount orientation before enabling physical distance conditions.

For the Unitree-published `/utlidar/cloud_livox_mid360` stream, which uses `livox_frame`, the installer now publishes the URDF-derived `torso_link → livox_frame` frame alias so the cloud can be resolved through the robot's joint-state TF tree. This is explicitly a nominal model transform, not independent mount calibration. The installer stores the URDF and collision model under `~/.config/uni-edu-studio/` so the backend does not depend on a model file being present in a generated frontend asset directory.

The distance provider waits up to 200 ms for TF at each cloud's capture timestamp using a dedicated TF listener thread. It will not use the latest transform as a substitute: if no timestamp-valid base/mount transform arrives, that LiDAR measurement is rejected and the distance endpoint remains unavailable. The teacher preview still shows the fresh cloud in its sensor frame while TF is unavailable, clearly labeled as not robot-aligned; once TF is valid, it switches to the base-frame preview. Verify that the robot publishes fresh `/tf` and `/tf_static` data (and `/joint_states` where needed) when the provider logs TF extrapolation errors.

The managed ROS 2 driver publishes PointCloud2 at `/mid360/livox/lidar` and IMU at `/mid360/livox/imu`. Do not launch a second Livox driver on the same device/ports.

## 2. Connect camera sources

The provider subscribes to camera image topics visible during installation. It relays ROS `sensor_msgs/msg/Image` topics, including `rgb8`, `bgr8`, `rgba8`, `bgra8`, `mono8`, `16UC1`, `mono16`, and `32FC1`. It does not record frames.

The primary installer enables automatic D435i startup:

```bash
G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

On Ubuntu 22.04 it creates the user service `uni-edu-d435i.service`; on Ubuntu 20.04 it creates the system service `uni-edu-d435i.service` running the Humble camera container with USB/V4L2 device access. Both paths build the pinned `vendor/librealsense` SDK and `vendor/realsense-ros` ROS wrapper locally, then start color, depth, gyro, and accel streams. With camera auto-start enabled, the installer also installs a host udev permission rule for the D435i USB ID `8086:0b3a` and reloads udev. The SDK build uses librealsense's RSUSB backend and does not apply kernel patches. The upstream [librealsense guide](https://github.com/realsenseai/librealsense/blob/50d06ec64d2c9b3d857ba0a1cb9cd04a38ef2160/doc/installation.md) says patched kernel modules are optional for cameras not recognized by the stock kernel driver. Do not run its kernel-patching scripts unless evidence from host USB/V4L2 diagnostics shows that the stock driver lacks required support. Set `G1_D435I_AUTO_START=0` only if a separate externally managed RealSense launch owns the camera. If the camera is absent during installation, the expected image topics remain allowlisted and start reporting live frames once the D435i is connected. The setup does not claim camera calibration; intrinsics and camera-LiDAR extrinsics remain unverified until physically validated.

On Ubuntu 20.04, do not source `/opt/ros/humble/setup.bash` or launch `realsense2_camera` from the host, which may have ROS Foxy instead. The camera and sensor provider are separate services; check the camera service with:

```bash
sudo systemctl status uni-edu-d435i --no-pager
sudo journalctl -u uni-edu-d435i -n 80 --no-pager
```

The camera container receives `/dev/bus/usb`, the host `/dev/video*` V4L2 nodes, and `/dev/hidraw*` nodes present when the installer runs. Check that the host has camera nodes and inspect the sensor-provider service separately:

```bash
ls -l /dev/video* /dev/hidraw*
sudo systemctl status uni-edu-lidar-provider
sudo journalctl -u uni-edu-lidar-provider -n 80 --no-pager
```

The installer reports which camera device nodes it passes through. If the camera is plugged in after installation or its device-node numbers change, rerun the installer to regenerate the container device list. If the host has no `/dev/video*` nodes, investigate host USB/V4L2 enumeration before debugging Docker; `lsusb -t` should show the RealSense video interfaces. The upstream [librealsense Ubuntu installation guide](https://github.com/realsenseai/librealsense/blob/50d06ec64d2c9b3d857ba0a1cb9cd04a38ef2160/doc/installation.md) recommends its udev permissions script and notes that patched kernel modules are optional for newly released cameras not recognized by the stock driver. Do not patch the robot's kernel unless host-side evidence shows the stock driver lacks required support.

On Ubuntu 22.04, the D435i service runs on the Humble host. Check it with:

```bash
systemctl --user status uni-edu-d435i
journalctl --user -u uni-edu-d435i -n 80 --no-pager
```

The common wrapper topics are `/camera/camera/color/image_raw` and `/camera/camera/depth/image_rect_raw`; use the live topic names and frame IDs reported by the running driver rather than assuming these defaults. On Ubuntu 20.04, inspect the Humble container directly:

```bash
sudo docker exec uni-edu-lidar-provider bash -lc \
  'source /opt/ros/humble/setup.bash && ros2 topic list | grep -E "image_raw|image_rect_raw|camera_info|/imu"'
sudo docker exec -it uni-edu-lidar-provider bash -lc \
  'source /opt/ros/humble/setup.bash && timeout 10s ros2 topic echo --once --field header.frame_id /camera/camera/color/image_raw'
sudo docker exec -it uni-edu-lidar-provider bash -lc \
  'source /opt/ros/humble/setup.bash && timeout 10s ros2 topic echo --once --field header.frame_id /camera/camera/depth/image_rect_raw'
```

These commands are bounded so they do not wait indefinitely. If either prints no frame ID before timing out, the topic is visible in the ROS graph but no matching image message arrived. Check that images are actually arriving with `ros2 topic hz` from the same ROS environment. On Ubuntu 20.04, run:

```bash
sudo docker exec -it uni-edu-lidar-provider bash -lc \
  'source /opt/ros/humble/setup.bash && timeout 10s ros2 topic hz /camera/camera/color/image_raw'
```

On Ubuntu 22.04, source Humble on the host first, then run `ros2 topic hz` for each image topic. ROS Foxy on the Ubuntu 20.04 host does not support the Humble `--once --field` syntax; its topic list alone does not confirm fresh messages.

After starting a camera driver that was absent during the initial installation, rerun the installer command in section 1 so its fresh image topics and exact frame IDs are added to the provider allowlist. Preserve any already-discovered Unitree image topics when overriding `G1_CAMERA_TOPICS_JSON`.

The teacher-only **Sensors and diagnostics** panel provides:

- **Preview point cloud** — a transient top view of the latest bounded MID-360 point sample; it is labeled sensor-frame-only until a valid base transform is available.
- **Preview** beside each discovered image topic — displays RGB or depth data.
- **Live telemetry** — short in-memory histories of LowState IMU and available odometry/localization poses.

Preview routes require teacher authentication, enforce request/frame size and freshness limits, disable caching, and do not write images or telemetry to disk.

## 3. Calibration and safe operating state

The G1 URDF and collision geometry provide nominal starting values only. In particular, the model-derived sensor mount and footprint are not measurements of the physical robot. Livox tag filtering discards returns whose low tag nibble is nonzero when the driver includes a `tag` field.

On a new installation, axis alignment and metric calibration confirmations default to **off**. A live TF that agrees with the URDF is not independent physical evidence. While confirmations are off:

- Sensor diagnostics, previews, camera relay, IMU, and pose samples remain available.
- LiDAR distance conditions stay fail-closed and report that calibration is pending.
- Do not set confirmation flags based only on the nominal model or a successful ROS connection.

The provider now automatically collects 20 consecutive matching live model/TF samples and persists the model-derived candidate to
`~/.config/uni-edu-studio/sensor-calibration.json`. This is automatic candidate stabilization, not physical calibration:
it does not prove the mount, footprint, camera intrinsics, camera-LiDAR extrinsic, or locomotion scale. The cache is invalidated
when the G1 model fingerprint or sensor identity/frame changes.

Only after separately verifying the physical LiDAR axis/mount and the robot footprint/distance response against known references should an operator re-run installation with explicit confirmations:

```bash
G1_LIDAR_AXIS_CONFIRMED=1 \
G1_DISTANCE_CALIBRATION_CONFIRMED=1 \
G1_LIDAR_MOUNT_CONFIRMED=1 \
G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" \
INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

These are operator assertions, not automatic calibration. Reset them to `0` and rerun the same installer to disable distance conditions. The application does not currently have independent on-robot measurements that can certify the mount, footprint, or camera-to-LiDAR transform. Do not enable camera/LiDAR fusion using the sample values in `vendor/g1_lidar/fast_livo2_config`; their camera extrinsic and intrinsics are explicitly placeholders.

## 4. Mapping source and conflict prevention

`G1_MAPPING_MODE` defaults to `robot_localization`, which uses localization/odometry topics published by the robot. Keep this mode for normal G1 operation. The application provider does not start a second mapper.

The primary installer also enables `uni-edu-slam.service` on a host ROS 2 Humble installation. It starts the managed MID-360 scan conversion, ROS clock restamping, `/dog_odom` to TF relay, and `slam_toolbox` mapping without starting a locomotion controller. Set `G1_SLAM_AUTO_START=0` only when an external mapper owns localization. Nav2 is additionally started automatically when a commissioned saved occupancy map is supplied:

```bash
G1_NAV2_MAP_YAML=/absolute/path/to/atrium_2d.yaml \
G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" \
INSTALL_G1_LIDAR=1 \
bash backend/install_g1_service.sh
```

Starting SLAM/Nav2 packages or services does not enable route execution. `G1_NAV_EXECUTION_ENABLED`, controller ownership, and the `/cmd_vel` bridge remain off until onsite commissioning verifies the map, TF, odometry, health topics, e-stop, stop behavior, and motion limits.

FAST-LIVO2 is experimental and is not launched by the installer. Its config now points at the managed MID-360 topics, but LiDAR-to-IMU and camera extrinsics still require physical calibration. The helper script refuses normal launch unless `G1_MAPPING_MODE=fast_livo2`, explicit LiDAR/IMU calibration confirmation is supplied, the image-fusion configuration no longer contains TODO placeholders, and no known robot-localization topics are active. It also does not launch a second Livox driver by default.

For an explicitly selected, manual FAST-LIVO2 trial, first ensure the robot's mapper is stopped and then configure/reinstall with:

```bash
G1_MAPPING_MODE=fast_livo2 G1_SDK_ENV_DIR="$HOME/venvs/g1-sdk" INSTALL_G1_LIDAR=1 bash backend/install_g1_service.sh
```

Do not set the calibration-confirmation variables until verified. The helper's topic check is a guard, not proof that all competing publishers have stopped. If any robot localization topics remain active, use the default robot mode instead.

## 5. Verify and troubleshoot

1. In the app, sign in as a teacher, open **Sensors and diagnostics**, and select **Discover sensors**.
2. Confirm that MID-360 has fresh `/mid360/livox/lidar` point clouds in its expected frame and that camera image topics show fresh timestamps.
3. Use the preview controls to inspect orientation, frame IDs, depth values, and data age. The preview is diagnostic; visual alignment alone does not calibrate an extrinsic.
4. On the robot, inspect managed services:

   ```bash
   systemctl --user status uni-edu-studio uni-edu-lidar-provider uni-edu-lidar-driver
   journalctl --user -u uni-edu-lidar-provider -n 100 --no-pager
   ```

5. If the driver or camera starts after the app, rerun discovery. To add a previously absent camera topic to the provider's startup allowlist, rerun the installer after the topic has fresh messages and a valid `header.frame_id`.

If diagnostics show a ROS connection but no fresh data, check the NIC route, topic type, QoS, frame IDs, and whether a second driver is competing for the sensor. No command in this document has been tested against a live robot in this workspace; verify the exact hardware, interface names, camera package availability, and calibration on the G1 before enabling physical distance conditions.
