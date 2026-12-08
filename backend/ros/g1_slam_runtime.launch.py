import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    script_dir = os.path.dirname(__file__)
    pointcloud_topic = LaunchConfiguration("pointcloud_topic")
    base_frame = LaunchConfiguration("base_frame")
    odom_topic = LaunchConfiguration("odom_topic")
    odom_frame = LaunchConfiguration("odom_frame")
    map_frame = LaunchConfiguration("map_frame")
    scan_topic = LaunchConfiguration("scan_topic")

    return LaunchDescription([
        DeclareLaunchArgument("pointcloud_topic", default_value="/mid360/livox/lidar"),
        DeclareLaunchArgument("base_frame", default_value="pelvis"),
        DeclareLaunchArgument("odom_topic", default_value="/dog_odom"),
        DeclareLaunchArgument("odom_frame", default_value="odom"),
        DeclareLaunchArgument("map_frame", default_value="map"),
        DeclareLaunchArgument("scan_topic", default_value="/scan"),
        Node(
            package="pointcloud_to_laserscan",
            executable="pointcloud_to_laserscan_node",
            name="uni_edu_livox_scan",
            remappings=[
                ("cloud_in", pointcloud_topic),
                ("scan", "/scan_raw"),
            ],
            parameters=[{
                "target_frame": base_frame,
                "transform_tolerance": 0.1,
                "min_height": -0.15,
                "max_height": 0.15,
                "angle_min": -3.14159,
                "angle_max": 3.14159,
                "angle_increment": 0.0087,
                "range_min": 0.1,
                "range_max": 30.0,
                "use_inf": True,
                "inf_epsilon": 1.0,
            }],
            output="screen",
        ),
        Node(
            package="slam_toolbox",
            executable="async_slam_toolbox_node",
            name="uni_edu_slam_toolbox",
            remappings=[("scan", scan_topic)],
            parameters=[{
                "use_sim_time": False,
                "base_frame": base_frame,
                "odom_frame": odom_frame,
                "map_frame": map_frame,
                "mode": "mapping",
            }],
            output="screen",
        ),
        ExecuteProcess(
            cmd=["python3", os.path.join(script_dir, "scan_restamper.py")],
            output="screen",
        ),
        ExecuteProcess(
            cmd=[
                "python3",
                os.path.join(script_dir, "odom_tf_broadcaster.py"),
                "--ros-args",
                "-p",
                "odom_topic:=/dog_odom",
            ],
            output="screen",
        ),
    ])
