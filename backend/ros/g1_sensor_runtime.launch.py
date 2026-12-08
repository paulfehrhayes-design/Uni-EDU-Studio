from pathlib import Path
import os

from launch import LaunchDescription
from launch.actions import ExecuteProcess, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


def generate_launch_description():
    ros_dir = Path(__file__).resolve().parent
    project_root = ros_dir.parent
    if not (project_root / "g1_23dof.urdf.txt").is_file():
        project_root = ros_dir.parents[1]
    urdf_path = os.getenv(
        "G1_SENSOR_URDF_PATH",
        str(project_root / "g1_23dof.urdf.txt"),
    )
    with open(urdf_path, "r", encoding="utf-8") as urdf_file:
        robot_description = urdf_file.read()
    provider_path = project_root / "ros_lidar_provider.py"
    if not provider_path.is_file():
        provider_path = project_root / "backend" / "ros_lidar_provider.py"
    state_bridge_path = str(ros_dir / "g1_joint_state_bridge.py")
    lidar_frame_alias = os.getenv("G1_LIDAR_MODEL_MOUNT_ALIAS") == "1"
    lidar_source_frame = os.getenv("G1_DISTANCE_FRAME_ID", "").strip()
    model_mount_alias = None
    if lidar_frame_alias and lidar_source_frame:
        import sys

        sys.path.insert(0, str(project_root))
        from sensor_calibration import automatic_calibration_model

        model_mount_alias = automatic_calibration_model(
            urdf_path,
            os.getenv(
                "G1_SENSOR_GEOMETRY_PATH",
                str(project_root / "g1_23dof.xml"),
            ),
        )["mount"]
    nodes = [
        Node(
            package="robot_state_publisher",
            executable="robot_state_publisher",
            name="uni_edu_g1_robot_state_publisher",
            output="screen",
            parameters=[{"robot_description": robot_description}],
        ),
        ExecuteProcess(
            cmd=["python3", state_bridge_path],
            output="screen",
        ),
        ExecuteProcess(
            cmd=["python3", str(provider_path)],
            output="screen",
        ),
    ]
    if model_mount_alias is not None:
        translation = model_mount_alias["translation_m"]
        rotation = model_mount_alias["rotation_xyzw"]
        nodes.append(
            Node(
                package="tf2_ros",
                executable="static_transform_publisher",
                name="uni_edu_livox_model_frame_alias",
                output="screen",
                arguments=[
                    "--x", str(translation[0]),
                    "--y", str(translation[1]),
                    "--z", str(translation[2]),
                    "--qx", str(rotation[0]),
                    "--qy", str(rotation[1]),
                    "--qz", str(rotation[2]),
                    "--qw", str(rotation[3]),
                    "--frame-id", model_mount_alias["parent_frame"],
                    "--child-frame-id", lidar_source_frame,
                ],
            )
        )
    if (
        os.getenv("G1_LIDAR_ROS_RUNTIME") == "container"
        and os.getenv("G1_D435I_AUTO_START", "1") == "1"
    ):
        from ament_index_python.packages import get_package_share_directory

        camera_launch = (
            Path(get_package_share_directory("realsense2_camera"))
            / "launch"
            / "rs_launch.py"
        )
        nodes.append(
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(str(camera_launch)),
                launch_arguments={
                    "camera_name": "camera",
                    "enable_color": "true",
                    "enable_depth": "true",
                    "enable_gyro": "true",
                    "enable_accel": "true",
                    "unite_imu_method": "2",
                }.items(),
            )
        )
    return LaunchDescription(
        nodes
    )
