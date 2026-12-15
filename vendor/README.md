# Vendored sensor sources

These are complete source snapshots with upstream licenses preserved. Builds use these files locally rather than cloning sensor repositories during installation or image construction.

| Directory | Upstream repository | Revision |
| --- | --- | --- |
| `Livox-SDK2/` | `Livox-SDK/Livox-SDK2` | `c0796f04c143143899c87a773d9f6b7136453c0b` |
| `livox_ros_driver2/` | `Livox-SDK/livox_ros_driver2` | `21445540f0d100dc86a7e6df312dd70bbdb4afdf` |
| `librealsense/` | `realsenseai/librealsense` | `50d06ec64d2c9b3d857ba0a1cb9cd04a38ef2160` |

The two Livox trees were compared file-by-file with their upstream revisions. `librealsense/` is the complete source snapshot at the listed revision. `realsense-ros/` is also built locally as the ROS 2 wrapper against the vendored librealsense SDK.

The ROS Docker image and Ubuntu 22.04 host installer build the MID-360 driver and RealSense SDK/wrapper from these directories. The RealSense build uses librealsense's RSUSB backend; it does not apply kernel patches.
