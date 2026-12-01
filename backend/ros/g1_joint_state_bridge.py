#!/usr/bin/env python3

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from unitree_hg.msg import LowState

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from g1_joint_state import joint_state_values
from g1_low_state import extract_g1_low_state

LOW_STATE_RELAY_INTERVAL_SECONDS = 0.1
LOW_STATE_RELAY_TOPIC = os.getenv("G1_LOWSTATE_RELAY_TOPIC", "/uni_edu/low_state")


class G1JointStateBridge(Node):
    def __init__(self):
        super().__init__("uni_edu_g1_joint_state_bridge")
        self.joint_publisher = self.create_publisher(JointState, "/joint_states", 10)
        self.low_state_publisher = self.create_publisher(
            String,
            LOW_STATE_RELAY_TOPIC,
            qos_profile_sensor_data,
        )
        self.last_low_state_publish = 0.0
        self.create_subscription(
            LowState,
            os.getenv("G1_LIDAR_LOWSTATE_TOPIC", "/lowstate"),
            self.on_low_state,
            qos_profile_sensor_data,
        )
        self.received_state = False

    def on_low_state(self, message):
        try:
            names, positions = joint_state_values(message.motor_state)
        except (TypeError, ValueError) as error:
            self.get_logger().warning("Ignoring invalid G1 LowState: {}".format(error))
            return
        joint_state = JointState()
        joint_state.header.stamp = self.get_clock().now().to_msg()
        joint_state.name = names
        joint_state.position = positions
        self.joint_publisher.publish(joint_state)
        now = time.monotonic()
        if now - self.last_low_state_publish >= LOW_STATE_RELAY_INTERVAL_SECONDS:
            self.last_low_state_publish = now
            try:
                relay_sample = {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    **extract_g1_low_state(message),
                }
                relay_message = String()
                relay_message.data = json.dumps(
                    relay_sample,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                self.low_state_publisher.publish(relay_message)
            except (AttributeError, TypeError, ValueError, OverflowError) as error:
                self.get_logger().warning(
                    "Could not relay G1 LowState telemetry: {}".format(error),
                    throttle_duration_sec=5,
                )
        if not self.received_state:
            self.get_logger().info(
                "Publishing supported G1 joint states from {}.".format(
                    os.getenv("G1_LIDAR_LOWSTATE_TOPIC", "/lowstate")
                )
            )
            self.received_state = True


def main():
    rclpy.init()
    node = G1JointStateBridge()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
