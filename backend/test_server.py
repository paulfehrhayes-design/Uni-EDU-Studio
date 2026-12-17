import os
import re
import json
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import timedelta
import uuid
from unittest.mock import ANY, Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import server

app = server.app


class ServerClassroomTests(unittest.TestCase):
    def test_frontend_entry_routes_serve_the_built_page_without_browser_caching(self):
        with TestClient(server.app) as client:
            for path in ("/", "/arm-motion-planner", "/teacher-arm-demo"):
                response = client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn("no-store", response.headers["cache-control"])
                self.assertIn('id="root"', response.text)

    def test_legacy_mode_transition_is_teacher_only_and_uses_the_checked_request(self):
        request = server.LegacyModeTransitionRequest(
            mode="zero_movement",
            operator_confirmed_stable=True,
        )
        with patch.object(server, "send_legacy_mode_input") as send_input:
            with self.assertRaises(HTTPException) as raised:
                server.robot_mode_transition(request, {"role": "student"})
        self.assertEqual(raised.exception.status_code, 403)
        send_input.assert_not_called()

        with patch.object(
            server,
            "send_legacy_mode_input",
            return_value={"status": "input_sent", "mode": "zero_movement"},
        ) as send_input:
            result = server.robot_mode_transition(request, {"role": "teacher"})

        self.assertEqual(result["status"], "input_sent")
        send_input.assert_called_once_with("zero_movement", True)













    def test_classroom_code_library_includes_only_legacy_starters(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            response = client.get(
                "/api/classroom/codes",
                headers={"Authorization": "Bearer " + teacher["token"]},
            )

        payload = response.json()
        starters = payload["starter_codes"]
        self.assertEqual(response.status_code, 200)
        self.assertEqual({entry["controller_version"] for entry in starters}, {"legacy"})
        self.assertEqual(len(starters), 15)
        self.assertEqual(sum(entry["name"] == "turn-around-180" for entry in starters), 1)
        self.assertTrue(all(entry["builtin"] for entry in starters))

    def test_existing_duet_data_is_removed_and_legacy_recordings_are_migrated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "classroom.db")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE duet_motions (
                    motion_id TEXT, username TEXT, name TEXT, code TEXT, created_at TEXT
                );
                INSERT INTO duet_motions VALUES ('old-motion', 'teacher', 'Old', 'duet.walk(1)', 'created');
                CREATE TABLE duet_arm_recordings (
                    recording_id TEXT, username TEXT, name TEXT, frames TEXT, created_at TEXT,
                    captured_at TEXT, low_state_metadata TEXT, command_events TEXT,
                    controller_version TEXT, command TEXT, joint_names TEXT, capture_type TEXT
                );
                INSERT INTO duet_arm_recordings VALUES (
                    'old-recording', 'teacher', 'Old capture', '[]', 'created', '',
                    '{}', '[]', 'duet', 'old code', '[]', 'motion'
                );
                INSERT INTO duet_arm_recordings VALUES (
                    'legacy-recording', 'teacher', 'Legacy capture', '[]', 'created', '',
                    '{}', '[]', 'legacy', 'robot.walk(1)', '[]', 'motion'
                );
                CREATE TABLE starter_motions (
                    motion_id TEXT PRIMARY KEY, name TEXT,
                    controller_version TEXT CHECK (controller_version IN ('legacy', 'duet')), code TEXT,
                    created_by TEXT, created_at TEXT, updated_at TEXT
                );
                INSERT INTO starter_motions VALUES (
                    'old-starter', 'Old starter', 'duet', 'duet.walk(1)', 'teacher', 'created', 'updated'
                );
                INSERT INTO starter_motions VALUES (
                    'legacy-starter', 'Legacy starter', 'legacy', 'robot.walk(1)', 'teacher', 'created', 'updated'
                );
                CREATE TABLE queue (
                    id TEXT PRIMARY KEY, student TEXT, name TEXT, code TEXT, status TEXT,
                    created_at TEXT, controller_version TEXT, planner_request TEXT,
                    project_snapshot TEXT, result_project_owner TEXT, result_project_name TEXT
                );
                INSERT INTO queue VALUES (
                    'old-queue', 'teacher', 'Old queued motion', 'duet.walk(1)', 'queued',
                    'created', 'duet', NULL, NULL, NULL, NULL
                );
                INSERT INTO queue VALUES (
                    'legacy-queue', 'teacher', 'Legacy queued motion', 'robot.walk(1)', 'queued',
                    'created', 'legacy', NULL, NULL, NULL, NULL
                );
                CREATE TABLE projects (
                    id INTEGER PRIMARY KEY, username TEXT, name TEXT, scene_objects TEXT,
                    planner_waypoints TEXT, generated_code TEXT, duet_code TEXT, status TEXT,
                    updated_at TEXT
                );
                INSERT INTO projects VALUES (
                    1, 'teacher', 'Old project', '[]', '[]', '', 'old source', 'approved', 'updated'
                );
                """
            )
            conn.commit()
            conn.close()

            with patch.object(server, "DB_PATH", db_path):
                server.init_db()
                conn = server.get_db_connection()
                tables = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                self.assertNotIn("duet_motions", tables)
                self.assertNotIn("duet_arm_recordings", tables)
                self.assertNotIn("duet_code", {
                    row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()
                })
                starter_schema = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'starter_motions'"
                ).fetchone()[0]
                self.assertIn("CHECK (controller_version = 'legacy')", starter_schema)
                self.assertNotIn("duet", starter_schema.lower())
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM robot_motion_recordings").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    conn.execute("SELECT recording_id FROM robot_motion_recordings").fetchone()[0],
                    "legacy-recording",
                )
                self.assertEqual(
                    conn.execute("SELECT id FROM queue").fetchone()[0],
                    "legacy-queue",
                )
                conn.close()
                self.assertEqual(
                    [recording["id"] for recording in server.list_robot_motion_recordings_for_user("teacher")],
                    ["legacy-recording"],
                )
                self.assertEqual(
                    [motion["id"] for motion in server.list_shared_starter_motions()],
                    ["legacy-starter"],
                )
                self.assertEqual(
                    [item["id"] for item in server.list_queue_items()],
                    ["legacy-queue"],
                )

    def test_named_student_projects_wait_for_teacher_approval_and_never_overwrite(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            other_student = client.post(
                "/api/classroom/login",
                json={"username": "student2", "password": "student2"},
            ).json()
            headers = lambda login: {"Authorization": f"Bearer {login['token']}"}
            payload = {
                "name": "Classroom route",
                "sceneObjects": [{"id": "chair"}],
                "generatedCode": "robot.walk(1)",
            }
            saved = client.post(
                "/api/classroom/project/save-named",
                headers=headers(student),
                json=payload,
            )
            project = saved.json()["project"]
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(project["status"], "pending")
            self.assertEqual(project["sceneObjects"], [{"id": "chair"}])

            other_projects = client.get(
                "/api/classroom/projects",
                headers=headers(other_student),
            ).json()["projects"]
            self.assertNotIn(project["id"], [entry["id"] for entry in other_projects])
            self.assertEqual(
                client.get(
                    "/api/classroom/project",
                    headers=headers(other_student),
                    params={"owner": "student1", "name": "Classroom route"},
                ).status_code,
                404,
            )

            second = client.post(
                "/api/classroom/project/save-named",
                headers=headers(student),
                json=payload,
            ).json()["project"]
            self.assertNotEqual(second["id"], project["id"])
            self.assertEqual(second["name"], "Classroom route (2)")
            self.assertEqual(second["status"], "pending")

            self.assertEqual(
                client.post(
                    f"/api/classroom/project/{project['id']}/approve",
                    headers=headers(student),
                ).status_code,
                403,
            )
            approved = client.post(
                f"/api/classroom/project/{project['id']}/approve",
                headers=headers(teacher),
            )
            self.assertEqual(approved.status_code, 200)
            self.assertEqual(approved.json()["project"]["status"], "approved")
            self.assertIn(
                project["id"],
                [
                    entry["id"]
                    for entry in client.get(
                        "/api/classroom/projects",
                        headers=headers(other_student),
                    ).json()["projects"]
                ],
            )

    def test_teacher_shared_motions_are_validated_editable_and_expandable(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}

            legacy = client.post(
                "/api/classroom/starter-motions",
                headers=teacher_headers,
                json={
                    "name": "Ready walk",
                    "code": "robot.stand()\nrobot.walk(2)",
                    "controller_version": "legacy",
                },
            )
            unsupported_controller = client.post(
                "/api/classroom/starter-motions",
                headers=teacher_headers,
                json={
                    "name": "Unsupported walk",
                    "code": "duet.walk(1)",
                    "controller_version": "duet",
                },
            )
            self.assertEqual(legacy.status_code, 200)
            self.assertEqual(unsupported_controller.status_code, 422)
            legacy_motion = legacy.json()["motion"]
            self.assertEqual(
                server.expand_shared_motion_calls(
                    f'robot.shared_motion("{legacy_motion["id"]}")',
                    "legacy",
                ),
                "robot.stand()\nrobot.walk(2)",
            )
            with self.assertRaisesRegex(HTTPException, "Unsupported controller version"):
                server.expand_shared_motion_calls(
                    f'duet.shared_motion("{legacy_motion["id"]}")',
                    "duet",
                )
            self.assertEqual(
                client.post(
                    "/api/classroom/starter-motions",
                    headers=student_headers,
                    json={
                        "name": "Student motion",
                        "code": "robot.walk(1)",
                        "controller_version": "legacy",
                    },
                ).status_code,
                403,
            )
            motions = client.get(
                "/api/classroom/codes",
                headers=student_headers,
            ).json()["shared_motions"]
            self.assertEqual({motion["controller_version"] for motion in motions}, {"legacy"})

            updated = client.put(
                f"/api/classroom/starter-motions/{legacy_motion['id']}",
                headers=teacher_headers,
                json={"name": "Ready and walk", "code": "robot.stand()\nrobot.walk(3)"},
            )
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()["motion"]["id"], legacy_motion["id"])
            self.assertEqual(
                updated.json()["motion"]["code"],
                "robot.stand()\nrobot.walk(3)",
            )
            duplicate = client.post(
                f"/api/classroom/starter-motions/{legacy_motion['id']}/duplicate",
                headers=teacher_headers,
                json={},
            ).json()["motion"]
            self.assertNotEqual(duplicate["id"], legacy_motion["id"])
            self.assertEqual(duplicate["code"], updated.json()["motion"]["code"])
            self.assertEqual(
                client.delete(
                    f"/api/classroom/starter-motions/{duplicate['id']}",
                    headers=teacher_headers,
                ).status_code,
                200,
            )

    def test_sidebar_settings_are_shared_with_students_and_teacher_only_writable(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}

            initial = client.get("/api/classroom/sidebar-settings", headers=teacher_headers)
            saved = client.put(
                "/api/classroom/sidebar-settings",
                headers=teacher_headers,
                json={"locked_panels": ["blocks", "ide", "planner", "camera", "planner"]},
            )
            restored = client.get("/api/classroom/sidebar-settings", headers=teacher_headers)
            student_setting = client.get("/api/classroom/sidebar-settings", headers=student_headers)
            invalid = client.put(
                "/api/classroom/sidebar-settings",
                headers=teacher_headers,
                json={"locked_panels": ["settings"]},
            )
            student_write = client.put(
                "/api/classroom/sidebar-settings",
                headers=student_headers,
                json={"locked_panels": []},
            )

        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json(), {"locked_panels": [], "configured": False})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json(), {"locked_panels": ["blocks", "ide", "planner", "camera"], "configured": True})
        self.assertEqual(restored.json(), saved.json())
        self.assertEqual(student_setting.status_code, 200)
        self.assertEqual(student_setting.json(), saved.json())
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(student_write.status_code, 403)

    def test_locomotion_heading_setting_is_teacher_only_and_persisted_per_account(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            initial = client.get("/api/classroom/locomotion-heading", headers=teacher_headers)
            saved = client.put(
                "/api/classroom/locomotion-heading",
                headers=teacher_headers,
                json={"heading_correction_mode": "calibrated_open_loop"},
            )
            restored = client.get("/api/classroom/locomotion-heading", headers=teacher_headers)
            invalid = client.put(
                "/api/classroom/locomotion-heading",
                headers=teacher_headers,
                json={"heading_correction_mode": "unknown"},
            )
            student_read = client.get("/api/classroom/locomotion-heading", headers=student_headers)
            student_write = client.put(
                "/api/classroom/locomotion-heading",
                headers=student_headers,
                json={"heading_correction_mode": "imu_assisted"},
            )

        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json(), {"heading_correction_mode": "imu_assisted"})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json(), {"heading_correction_mode": "calibrated_open_loop"})
        self.assertEqual(restored.json(), saved.json())
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(student_read.status_code, 403)
        self.assertEqual(student_write.status_code, 403)

    def test_sidebar_settings_migrate_from_existing_teacher_preferences(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            conn = server.get_db_connection()
            conn.execute(
                """
                INSERT INTO teacher_sidebar_settings (username, locked_panels, updated_at)
                VALUES (?, ?, ?)
                """,
                ("teacher", json.dumps(["blocks", "camera"]), "2026-01-01 00:00:00"),
            )
            conn.commit()
            conn.close()
            server.init_db()

            teacher = TestClient(app).post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            settings = TestClient(app).get(
                "/api/classroom/sidebar-settings",
                headers={"Authorization": f"Bearer {teacher['token']}"},
            )

        self.assertEqual(settings.status_code, 200)
        self.assertEqual(
            settings.json(),
            {"locked_panels": ["blocks", "camera"], "configured": True},
        )

    def test_simulation_visibility_is_shared_with_students_and_teacher_only_writable(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            initial = client.get(
                "/api/classroom/simulation-visibility",
                headers=teacher_headers,
            )
            saved = client.put(
                "/api/classroom/simulation-visibility",
                headers=teacher_headers,
                json={"show_simulation": False},
            )
            student_setting = client.get(
                "/api/classroom/simulation-visibility",
                headers=student_headers,
            )
            student_write = client.put(
                "/api/classroom/simulation-visibility",
                headers=student_headers,
                json={"show_simulation": True},
            )
            restored = client.get(
                "/api/classroom/simulation-visibility",
                headers=teacher_headers,
            )

        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json(), {"show_simulation": True})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json(), {"show_simulation": False})
        self.assertEqual(student_setting.status_code, 200)
        self.assertEqual(student_setting.json(), {"show_simulation": False})
        self.assertEqual(student_write.status_code, 403)
        self.assertEqual(restored.json(), {"show_simulation": False})

    def test_command_visibility_is_shared_with_students_and_teacher_only_writable(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            initial = client.get(
                "/api/classroom/command-visibility",
                headers=teacher_headers,
            )
            saved = client.put(
                "/api/classroom/command-visibility",
                headers=teacher_headers,
                json={"hidden_command_types": ["g1_command_turn", "g1_command_turn"]},
            )
            student_setting = client.get(
                "/api/classroom/command-visibility",
                headers=student_headers,
            )
            student_write = client.put(
                "/api/classroom/command-visibility",
                headers=student_headers,
                json={"hidden_command_types": []},
            )
            invalid = client.put(
                "/api/classroom/command-visibility",
                headers=teacher_headers,
                json={"hidden_command_types": ["not a block type"]},
            )

        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json(), {"hidden_command_types": [], "configured": True})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(
            saved.json(),
            {"hidden_command_types": ["g1_command_turn"], "configured": True},
        )
        self.assertEqual(student_setting.json(), saved.json())
        self.assertEqual(student_write.status_code, 403)
        self.assertEqual(invalid.status_code, 422)

    def test_planner_mode_setting_is_teacher_controlled_and_shared(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            result = server.update_planner_settings(
                server.PlannerSettingsRequest(active_mode="sensor_corrected"),
                {"role": "teacher", "username": "teacher"},
            )
            self.assertEqual(result["active_mode"], "sensor_corrected")
            self.assertEqual(
                server.get_planner_settings({"role": "student", "username": "student1"}),
                {"active_mode": "sensor_corrected"},
            )
            with self.assertRaisesRegex(HTTPException, "Teacher role required"):
                server.update_planner_settings(
                    server.PlannerSettingsRequest(active_mode="autonomous"),
                    {"role": "student", "username": "student1"},
                )

    def test_saved_path_project_round_trips_mode_label_variants_and_plain_code(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            project = server.save_project_for_user(
                "student1",
                {
                    "name": "checkpointed-classroom-route",
                    "plannerWaypoints": [{"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 0.0}],
                    "generatedCode": "robot.stand()\nrobot.walktime(2.5)",
                    "plannerMode": "sensor_corrected",
                    "plannerLabel": "checkpointed-classroom-route",
                    "plannerVariants": {"initial": "robot.walktime(2)", "corrected": "robot.walktime(2.5)"},
                    "selectedPlannerVariant": "corrected",
                },
            )
            self.assertEqual(project["plannerMode"], "sensor_corrected")
            self.assertEqual(project["plannerLabel"], "checkpointed-classroom-route")
            self.assertEqual(project["selectedPlannerVariant"], "corrected")
            self.assertEqual(project["generatedCode"], "robot.stand()\nrobot.walktime(2.5)\n")
            library_project = server.list_projects_for_user("student1")[0]
            self.assertEqual(library_project["plannerVariants"]["corrected"], "robot.walktime(2.5)")

    def test_checkpointed_sdk_route_fails_closed_without_deployment_enablement(self):
        request = server.CheckpointedPlannerRequest(
            waypoints=[{"x": 0.0, "y": 0.0}, {"x": 0.5, "y": 0.0}]
        )
        with patch.dict(
            os.environ,
            {
                "G1_SDK_CHECKPOINTED_PLANNER_ENABLED": "",
                "G1_SDK_CHECKPOINTED_PLANNER_OWNER_CONFIRMED": "1",
            },
        ):
            with self.assertRaisesRegex(HTTPException, "deployment-disabled"):
                server.run_checkpointed_planner(request, {"role": "teacher", "username": "teacher"})

    def test_checkpointed_sdk_route_uses_live_pose_at_waypoint_checkpoints(self):
        request = server.CheckpointedPlannerRequest(
            waypoints=[{"x": 0.5, "y": 0.0}, {"x": 1.0, "y": 0.0}]
        )
        poses = iter([
            (0.0, 0.0),
            (0.0, 0.0),
            (0.5, 0.0),
            (0.5, 0.0),
            (1.0, 0.0),
        ])

        def localization_snapshot():
            x, y = next(poses)
            return {
                "localization": {
                    "ready": True,
                    "frame_id": "map",
                    "pose": {"x": x, "y": y, "yaw_rad": 0.0},
                },
                "pointcloudReady": True,
                "estop": {"ready": True},
                "robotHealth": {"ready": True},
            }

        executions = []

        def execute(code, **_kwargs):
            executions.append(code)
            result = {"status": "completed", "commandsExecuted": 1}
            if code != "robot.stand()":
                result["warnings"] = ["Fresh IMU yaw was unavailable; using calibrated open-loop correction."]
            return result

        with patch.dict(
            os.environ,
            {
                "G1_SDK_CHECKPOINTED_PLANNER_ENABLED": "1",
                "G1_SDK_CHECKPOINTED_PLANNER_OWNER_CONFIRMED": "1",
            },
        ), patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "robot_status", return_value={"sdkAvailable": True, "running": False}
        ), patch.object(server, "navigation_bridge_status", side_effect=localization_snapshot), patch.object(
            server, "execute_robot_program", side_effect=execute
        ):
            result = server.run_checkpointed_planner(
                request, {"role": "teacher", "username": "teacher"}
            )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["checkpoints"]), 2)
        self.assertTrue(all(checkpoint["error_m"] <= 0.25 for checkpoint in result["checkpoints"]))
        self.assertIn("robot.walktime", result["correctedCode"])
        self.assertEqual(len(result["warnings"]), 1)
        self.assertEqual(executions[0], "robot.stand()")
        self.assertEqual(executions[-1], "robot.stand()")

    def test_teacher_can_capture_publish_and_share_validated_lidar_map(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            job_id = "12345678-1234-1234-1234-123456789abc"
            map_snapshot = {
                "ready": True,
                "map": {
                    "map_id": "classroom",
                    "version": "v-room-1",
                    "frame_id": "map",
                    "resolution_m": 0.05,
                    "width": 2,
                    "height": 2,
                    "origin": {"x": -0.05, "y": -0.05, "yaw_rad": 0.0},
                    "updated_at": "2026-10-14T17:00:00+00:00",
                },
                "data": [0, 100, -1, 50],
            }
            pointcloud = {
                "job_id": job_id,
                "frame_id": "map",
                "captured_at": "2026-10-14T17:00:00+00:00",
                "point_count": 1000,
                "points": [{"x": 1.0, "y": 2.0, "z": 0.5}] * 1000,
            }
            with patch.object(
                server, "robot_status", return_value={"running": False}
            ), patch.object(
                server, "_select_navigation_controller_mode", return_value="legacy"
            ), patch.object(
                server, "navigation_start_scan",
                side_effect=lambda requested_id: {
                    "job_id": requested_id,
                    "status": "scanning",
                    "rotation_status": "submitted",
                    "rotation_radians": 0.0,
                    "point_count": 0,
                    "preview_points": [],
                },
            ), patch.object(
                server, "navigation_scan_status",
                side_effect=lambda requested_id: {
                    "job_id": requested_id,
                    "status": "scanning",
                    "rotation_status": "completed",
                    "rotation_radians": 6.283185307179586,
                    "point_count": 1000,
                    "preview_points": [],
                },
            ), patch.object(
                server, "navigation_complete_scan",
                side_effect=lambda requested_id: {
                    "job_id": requested_id, "status": "completed",
                    "map_id": "classroom", "map_version": "v-room-1",
                    "frame_id": "map",
                },
            ), patch.object(
                server, "navigation_scan_map_snapshot", return_value=map_snapshot
            ), patch.object(
                server, "navigation_scan_pointcloud", return_value=pointcloud
            ):
                unconfirmed = client.post(
                    "/api/lidar/scan",
                    headers=teacher_headers,
                    json={"confirm_rotation": False},
                )
                started = client.post(
                    "/api/lidar/scan",
                    headers=teacher_headers,
                    json={"confirm_rotation": True},
                )
                job_id = started.json()["job_id"]
                status = client.get(f"/api/lidar/scan/{job_id}", headers=teacher_headers)
                blocked_sdk = client.post(
                    "/api/run",
                    headers=teacher_headers,
                    json={"code": "robot.walk(1)"},
                )
                completed = client.post(
                    f"/api/lidar/scan/{job_id}/complete", headers=teacher_headers
                )

            published = client.post(
                "/api/lidar/map/publish",
                headers=teacher_headers,
                json={"job_id": job_id},
            )
            hidden_student_map = client.get("/api/lidar/map", headers=student_headers)
            forbidden_toggle = client.put(
                "/api/lidar/settings",
                headers=student_headers,
                json={"show_shared_overlay": True},
            )
            hidden_student_settings = client.get(
                "/api/lidar/settings", headers=student_headers
            )
            enabled = client.put(
                "/api/lidar/settings",
                headers=teacher_headers,
                json={"show_shared_overlay": True},
            )
            shared_student_settings = client.get(
                "/api/lidar/settings", headers=student_headers
            )
            shared_student_map = client.get("/api/lidar/map", headers=student_headers)

        self.assertEqual(started.status_code, 200)
        self.assertEqual(unconfirmed.status_code, 400)
        self.assertEqual(started.json()["rotation_status"], "submitted")
        self.assertEqual(status.json()["point_count"], 1000)
        self.assertEqual(blocked_sdk.status_code, 409)
        self.assertIn("LiDAR scan", blocked_sdk.json()["detail"])
        self.assertEqual(completed.status_code, 200)
        self.assertEqual(published.json()["status"], "published")
        self.assertFalse(hidden_student_map.json()["enabled"])
        self.assertEqual(forbidden_toggle.status_code, 403)
        self.assertFalse(hidden_student_settings.json()["show_shared_overlay"])
        self.assertTrue(enabled.json()["show_shared_overlay"])
        self.assertTrue(shared_student_settings.json()["show_shared_overlay"])
        self.assertEqual(shared_student_map.json()["map"]["map"]["version"], "v-room-1")
        self.assertEqual(shared_student_map.json()["pointcloud"]["point_count"], 1000)

    def test_authenticated_lidar_websocket_streams_live_status(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            session = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            enabled = client.put(
                "/api/lidar/settings",
                headers={"Authorization": f"Bearer {teacher['token']}"},
                json={"show_shared_overlay": True},
            )
            bridge_status = {
                "ready": False,
                "status": "unavailable",
                "map": None,
                "localization": {"ready": False},
                "diagnostics": {
                    "topics": {"pointcloud": "/mid360/livox/lidar"},
                },
                "error": "bridge unavailable",
            }
            with patch.object(server, "active_lidar_scan", return_value=None), \
                    patch.object(server, "navigation_bridge_status", return_value=bridge_status), \
                    patch.object(server, "get_shared_lidar_map_version", return_value=None), \
                    patch.object(server, "get_shared_lidar_overlay_enabled", return_value=True):
                with client.websocket_connect(
                    "/api/lidar/live",
                    subprotocols=[f"edu-auth.{session['token']}"],
                ) as websocket:
                    update = websocket.receive_json()

        self.assertEqual(update["type"], "live_update")
        self.assertFalse(update["navigation"]["ready"])
        self.assertEqual(
            update["navigation"]["diagnostics"]["topics"]["pointcloud"],
            "/mid360/livox/lidar",
        )
        self.assertEqual(enabled.status_code, 200)
        self.assertTrue(update["shared_overlay_enabled"])

    def test_calibration_load_test_is_teacher_only_stationary_and_read_only(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            with patch.object(server, "_CALIBRATION_LOAD_TEST_DURATION_SECONDS", 0.08), \
                    patch.object(server, "_CALIBRATION_LOAD_TEST_LOW_STATE_INTERVAL_SECONDS", 0.01), \
                    patch.object(server, "ensure_sdk_motion_available"), \
                    patch.object(
                        server, "robot_status",
                        return_value={"sdkAvailable": True, "running": False},
                    ) as robot_status_mock, \
                    patch.object(server, "active_navigation_operation", return_value=None), \
                    patch.object(server, "active_lidar_scan", return_value=None), \
                    patch.object(server, "robot_low_state", return_value={
                        "status": "available", "age_ms": 5,
                    }), patch.object(server, "get_robot_pose", return_value={"ready": True}), \
                    patch.object(
                        server, "get_robot_joint_state",
                        return_value={"age_ms": 5},
                    ), patch.object(
                        server, "probe_locomotion_fsm",
                        side_effect=[
                            {"status": "ok", "fsm_id": 500, "elapsed_ms": 1},
                            {"status": "ok", "fsm_id": 500, "elapsed_ms": 1},
                        ],
                    ) as fsm_probe, patch.object(server, "execute_robot_program") as execute:
                refused = client.post(
                    "/api/robot/calibration-load-test",
                    headers=teacher_headers,
                    json={"confirm_stationary": False, "sample_hz": 10},
                )
                forbidden = client.post(
                    "/api/robot/calibration-load-test",
                    headers=student_headers,
                    json={"confirm_stationary": True, "sample_hz": 10},
                )
                result = client.post(
                    "/api/robot/calibration-load-test",
                    headers=teacher_headers,
                    json={"confirm_stationary": True, "sample_hz": 10},
                )
                robot_status_mock.return_value = {"sdkAvailable": True, "running": True}
                refused_while_running = client.post(
                    "/api/robot/calibration-load-test",
                    headers=teacher_headers,
                    json={"confirm_stationary": True, "sample_hz": 10},
                )
                invalid_rate = client.post(
                    "/api/robot/calibration-load-test",
                    headers=teacher_headers,
                    json={"confirm_stationary": True, "sample_hz": 5},
                )

        self.assertEqual(refused.status_code, 400)
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(refused_while_running.status_code, 409)
        self.assertEqual(invalid_rate.status_code, 422)
        report = result.json()
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["movement_commands_sent"], 0)
        self.assertEqual(report["requested_sample_hz"], 10)
        self.assertGreater(report["sample_cycles"], 0)
        self.assertEqual(report["sensors"]["pose"]["successful"], report["sample_cycles"])
        self.assertEqual(report["sensors"]["joint_state"]["successful"], report["sample_cycles"])
        self.assertEqual(report["fsm_probe_before"]["fsm_id"], 500)
        self.assertEqual(report["fsm_probe_under_load"]["fsm_id"], 500)
        self.assertEqual(fsm_probe.call_count, 2)
        execute.assert_not_called()

    def test_navigation_status_is_teacher_only_and_records_map_versions(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            bridge_status = {
                "status": "ready",
                "ready": True,
                "bridgeReady": True,
                "localization": {
                    "ready": True,
                    "frame_id": "map",
                    "pose": {"x": 1.0, "y": 2.0, "yaw_rad": 0.2},
                    "timestamp": "2026-10-14T17:00:00+00:00",
                    "age_ms": 50,
                },
                "plannerReady": True,
                "map": {
                    "map_id": "classroom",
                    "version": "v1",
                    "frame_id": "map",
                    "resolution_m": 0.05,
                    "width": 100,
                    "height": 80,
                    "origin": {"x": -2.5, "y": -2.0},
                    "updated_at": "2026-10-13T17:00:00+00:00",
                },
                "error": None,
            }

            with patch.object(server, "navigation_bridge_status", return_value=bridge_status):
                response = client.get("/api/navigation/status", headers=teacher_headers)
                denied = client.get("/api/navigation/status", headers=student_headers)
                anonymous = client.get("/api/navigation/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")
        self.assertEqual(response.json()["knownMapVersions"][0]["version"], "v1")
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(anonymous.status_code, 401)

    def test_navigation_map_endpoint_is_available_for_authenticated_planning_and_read_only(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            snapshot = {
                "ready": True,
                "map": {
                    "map_id": "classroom",
                    "version": "v2",
                    "frame_id": "map",
                    "resolution_m": 0.05,
                    "width": 2,
                    "height": 2,
                    "origin": {"x": -0.05, "y": -0.05, "yaw_rad": 0.0},
                    "updated_at": "2026-10-14T17:00:00+00:00",
                },
                "data": [0, 100, -1, 50],
            }
            with patch.object(server, "navigation_map_snapshot", return_value=snapshot):
                response = client.get("/api/navigation/map", headers=teacher_headers)
                denied = client.get("/api/navigation/map", headers=student_headers)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], [0, 100, -1, 50])
        self.assertEqual(response.json()["knownMapVersions"][0]["version"], "v2")
        self.assertEqual(denied.status_code, 200)
        self.assertEqual(denied.json()["map"]["version"], "v2")

    def test_route_preview_is_available_for_authenticated_users_and_does_not_start_navigation(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            preview = {
                "map_id": "classroom",
                "version": "v4",
                "frame_id": "map",
                "planner_id": "GridBased",
                "path": [{"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 0.0}],
            }
            with patch.object(server, "robot_status", return_value={"running": False}), patch.object(
                server, "navigation_plan_route", return_value=preview
            ) as plan_route, patch.object(server, "navigation_start_route") as start_route:
                response = client.post(
                    "/api/navigation/plan",
                    headers=teacher_headers,
                    json={
                        "map_id": "classroom",
                        "version": "v4",
                        "frame_id": "map",
                        "waypoints": [{"x": 1.0, "y": 0.0}],
                    },
                )
                denied = client.post(
                    "/api/navigation/plan",
                    headers=student_headers,
                    json={
                        "map_id": "classroom",
                        "version": "v4",
                        "frame_id": "map",
                        "waypoints": [{"x": 1.0, "y": 0.0}],
                    },
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), preview)
        self.assertEqual(plan_route.call_count, 2)
        self.assertTrue(all(call.kwargs["planner_mode"] == "static" for call in plan_route.call_args_list))
        start_route.assert_not_called()
        self.assertEqual(denied.status_code, 200)
        self.assertEqual(denied.json(), preview)

    def test_navigation_start_is_teacher_only_persists_operation_and_locks_sdk(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            route_request = {
                "map_id": "classroom",
                "version": "v4",
                "frame_id": "map",
                "waypoints": [{"x": 1.0, "y": 2.0}],
            }
            operation = {
                "operation_id": "12345678-1234-1234-1234-123456789abc",
                "status": "accepted",
            }
            def start_route(*args, **kwargs):
                kwargs["on_dispatch"]()
                return operation

            with patch.object(server, "robot_status", return_value={"running": False}), patch.object(
                server, "_select_navigation_controller_mode", return_value="legacy"
            ), patch.object(
                server, "navigation_start_route", side_effect=start_route
            ) as start_route:
                response = client.post(
                    "/api/navigation/start",
                    headers=teacher_headers,
                    json=route_request,
                )
                denied = client.post(
                    "/api/navigation/start",
                    headers=student_headers,
                    json=route_request,
                )

            blocked_sdk = client.post(
                "/api/run",
                headers=teacher_headers,
                json={"code": "robot.walk(1)"},
            )
            pinned_motion = server._navigation_motion_pin()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["operation_id"], operation["operation_id"])
        self.assertEqual(start_route.call_args.kwargs["planner_mode"], "static")
        self.assertEqual(pinned_motion["controller_mode"], "legacy")
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(blocked_sdk.status_code, 409)
        self.assertIn("owns locomotion", blocked_sdk.json()["detail"])

    def test_navigation_terminal_status_releases_sdk_lock_and_stop_requires_active_operation(self):
        client = TestClient(app)
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            headers = {"Authorization": f"Bearer {teacher['token']}"}
            operation_id = "12345678-1234-1234-1234-123456789abc"
            server.save_navigation_operation(
                {"operation_id": operation_id, "status": "accepted"},
                "teacher",
                {"map_id": "classroom", "version": "v4", "frame_id": "map", "waypoints": []},
            )
            with patch.object(
                server,
                "navigation_operation_status",
                return_value={"operation_id": operation_id, "status": "succeeded"},
            ):
                response = client.get(
                    f"/api/navigation/operation/{operation_id}",
                    headers=headers,
                )
            stop_response = client.post(
                f"/api/navigation/operation/{operation_id}/stop",
                headers=headers,
            )
            with patch.object(server, "execute_robot_program", return_value={"status": "completed"}):
                sdk_response = client.post(
                    "/api/run",
                    headers=headers,
                    json={"code": "robot.walk(1)"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "completed")
        self.assertEqual(stop_response.status_code, 409)
        self.assertEqual(sdk_response.status_code, 200)

    def test_github_proxy_requires_url(self):
        client = TestClient(app)
        response = client.get('/api/github-proxy')
        self.assertEqual(response.status_code, 400)

    def test_robot_connect_defaults_to_configured_unitree_interface(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        headers = {'Authorization': f"Bearer {teacher['token']}"}

        with patch.dict(os.environ, {'UNITREE_INTERFACE': 'eth0'}), patch.object(
            server,
            'connect_robot',
            return_value={'status': 'connected', 'interface': 'eth0', 'domain': 0},
        ) as connect:
            response = client.post('/api/robot/connect', headers=headers, json={})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['interface'], 'eth0')
        connect.assert_called_once_with('eth0')

    def test_robot_run_rejects_busy_motion_lock_instead_of_waiting(self):
        self.assertTrue(server._MOTION_START_LOCK.acquire(blocking=False))
        try:
            with self.assertRaises(HTTPException) as raised:
                server.run_code(
                    server.CodeRequest(code="robot.walk(1)"),
                    {"role": "teacher", "username": "teacher"},
                )
        finally:
            server._MOTION_START_LOCK.release()

        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("Another robot operation is active", raised.exception.detail)

    def test_robot_run_can_prepare_locomotion_for_calibration(self):
        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "execute_robot_program", return_value={"status": "completed"}
        ) as execute, patch.object(server, "stop_low_state_subscriber"):
            result = server.run_code(
                server.CodeRequest(
                    code="robot.walk(1)",
                    prepare_locomotion=True,
                    include_command_events=True,
                ),
                {"role": "teacher", "username": "teacher"},
            )

        self.assertEqual(result["status"], "completed")
        self.assertTrue(execute.call_args.kwargs["prepare_locomotion"])
        self.assertTrue(execute.call_args.kwargs["include_command_events"])
        self.assertEqual(
            execute.call_args.kwargs["heading_correction_mode"],
            "imu_assisted",
        )

    def test_robot_status_reports_distance_provider_only_to_teacher(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        student = client.post(
            '/api/classroom/login',
            json={'username': 'student1', 'password': 'student1'},
        ).json()
        teacher_headers = {'Authorization': f"Bearer {teacher['token']}"}
        student_headers = {'Authorization': f"Bearer {student['token']}"}
        sensor_status = {
            'status': 'ready',
            'ready': True,
            'distance_m': 0.8,
            'age_ms': 40,
        }

        with patch.object(server, 'robot_status', return_value={'sdkAvailable': True}), patch.object(
            server,
            'distance_sensor_status',
            return_value=sensor_status,
        ):
            response = client.get('/api/robot/status', headers=teacher_headers)
            denied = client.get('/api/robot/status', headers=student_headers)
            anonymous = client.get('/api/robot/status')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['distanceSensor'], sensor_status)
        self.assertEqual(response.headers['cache-control'], 'no-store, max-age=0')
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(anonymous.status_code, 401)

    def test_robot_status_does_not_query_lidar_until_sdk_connected(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        headers = {'Authorization': 'Bearer ' + teacher['token']}

        with patch.object(server, 'robot_status', return_value={'sdkAvailable': False}), patch.object(
            server,
            'distance_sensor_status',
        ) as sensor_status:
            response = client.get('/api/robot/status', headers=headers)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('distanceSensor', response.json())
        sensor_status.assert_not_called()

    def test_robot_pose_is_teacher_only_and_validates_fresh_ros_pose_samples(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        student = client.post(
            '/api/classroom/login',
            json={'username': 'student1', 'password': 'student1'},
        ).json()
        teacher_headers = {'Authorization': f"Bearer {teacher['token']}"}
        student_headers = {'Authorization': f"Bearer {student['token']}"}
        provider_payload = {
            'ready': True,
            'preferred_frame': 'odom',
            'poses': [
                {
                    'ready': True,
                    'frame_id': 'odom',
                    'base_frame': 'pelvis',
                    'x': 0.4,
                    'y': -0.2,
                    'z': 0.0,
                    'yaw_rad': 1.25,
                    'timestamp': '2026-03-01T10:00:00Z',
                    'age_ms': 20.0,
                    'source': 'odometry',
                },
                {
                    'ready': False,
                    'frame_id': 'map',
                    'base_frame': 'pelvis',
                    'error': 'No map transform.',
                },
            ],
            'error': None,
        }
        provider_response = Mock(status_code=200)
        provider_response.json.return_value = provider_payload
        with patch.dict(
            os.environ,
            {
                'G1_DISTANCE_PROVIDER_URL': 'http://127.0.0.1:8181/distance/front',
                'G1_DISTANCE_PROVIDER_TOKEN': 'provider-token',
            },
        ), patch.object(server.httpx, 'get', return_value=provider_response) as provider_get:
            response = client.get('/api/robot/pose', headers=teacher_headers)
            denied = client.get('/api/robot/pose', headers=student_headers)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ready'])
        self.assertEqual(response.json()['preferred_frame'], 'odom')
        self.assertEqual(response.json()['poses'][0]['yaw_rad'], 1.25)
        self.assertEqual(response.json()['poses'][0]['source'], 'odometry')
        self.assertEqual(response.headers['cache-control'], 'no-store, no-cache, max-age=0')
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(provider_get.call_args.args[0], 'http://127.0.0.1:8181/pose')

        provider_payload['poses'][0]['age_ms'] = 1001
        provider_response.json.return_value = provider_payload
        with patch.dict(
            os.environ,
            {
                'G1_DISTANCE_PROVIDER_URL': 'http://127.0.0.1:8181/distance/front',
                'G1_DISTANCE_PROVIDER_TOKEN': 'provider-token',
            },
        ), patch.object(server.httpx, 'get', return_value=provider_response):
            stale = client.get('/api/robot/pose', headers=teacher_headers)
        self.assertEqual(stale.status_code, 502)

    def test_robot_joint_state_opt_in_relays_ros_lowstate_without_breaking_joint_samples(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        headers = {'Authorization': f"Bearer {teacher['token']}"}
        low_state = {
            'status': 'available',
            'source': 'ros2:/uni_edu/low_state',
            'timestamp': '2026-03-01T10:00:00Z',
            'age_ms': 20,
            'motor_count': 27,
            'motor_state': [
                {'index': index, 'q': 0.1, 'dq': 0.2, 'tau_est': 0.3}
                for index in range(27)
            ],
            'imu_state': {
                'rpy': [0.1, 0.2, 0.3],
                'gyroscope': [0.4, 0.5, 0.6],
                'accelerometer': [0.7, 0.8, 0.9],
            },
            'motor_joint_mapping': [
                {'joint_name': name, 'motor_index': index}
                for name, index in server.JOINT_MOTOR_INDICES
            ],
        }
        provider_payload = {
            'joint_names': list(server.G1_JOINT_NAMES),
            'positions_rad': [0.1] * 23,
            'received_at': '2026-03-01T10:00:00Z',
            'age_ms': 20,
            'low_state': low_state,
        }
        provider_response = Mock(status_code=200)
        provider_response.json.return_value = provider_payload
        with patch.dict(
            os.environ,
            {
                'G1_DISTANCE_PROVIDER_URL': 'http://127.0.0.1:8181/distance/front',
                'G1_DISTANCE_PROVIDER_TOKEN': 'provider-token',
            },
        ), patch.object(server.httpx, 'get', return_value=provider_response) as provider_get:
            baseline = client.get('/api/robot/joint-state', headers=headers)
            opted_in = client.get(
                '/api/robot/joint-state?include_low_state=true',
                headers=headers,
            )

        self.assertEqual(baseline.status_code, 200)
        self.assertNotIn('low_state', baseline.json())
        self.assertEqual(provider_get.call_args_list[0].args[0], 'http://127.0.0.1:8181/joint_state')
        self.assertEqual(provider_get.call_args_list[1].args[0], 'http://127.0.0.1:8181/joint_state?include_low_state=true')
        self.assertEqual(opted_in.status_code, 200)
        self.assertEqual(opted_in.json()['low_state']['source'], 'ros2:/uni_edu/low_state')
        self.assertEqual(opted_in.json()['low_state']['motor_count'], 27)

        provider_payload['low_state']['motor_joint_mapping'] = []
        with patch.dict(
            os.environ,
            {
                'G1_DISTANCE_PROVIDER_URL': 'http://127.0.0.1:8181/distance/front',
                'G1_DISTANCE_PROVIDER_TOKEN': 'provider-token',
            },
        ), patch.object(server.httpx, 'get', return_value=provider_response):
            invalid_low_state = client.get(
                '/api/robot/joint-state?include_low_state=true',
                headers=headers,
            )
        self.assertEqual(invalid_low_state.status_code, 200)
        self.assertEqual(invalid_low_state.json()['positions_rad'], [0.1] * 23)
        self.assertEqual(invalid_low_state.json()['low_state']['status'], 'unavailable')

    def test_position_calibration_recording_persists_pose_and_requires_every_sample(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, 'DB_PATH', os.path.join(temp_dir, 'classroom.db')
        ):
            server.init_db()
            captured_at = server.datetime.now(server.timezone.utc)
            pose = server.RobotPoseSample(
                frame_id='odom',
                base_frame='pelvis',
                x=0.1,
                y=0.2,
                z=0.0,
                yaw_rad=0.4,
                timestamp=captured_at,
                age_ms=20,
                source='odometry',
            )
            frames = [
                server.RobotMotionRecordingFrame(time=0, joints=[0.0] * 23, pose=pose),
                server.RobotMotionRecordingFrame(
                    time=0.1,
                    joints=[0.1] * 23,
                    pose=pose.model_copy(update={'x': 0.2}),
                ),
            ]
            saved = server.save_robot_motion_recording_for_user(
                'teacher',
                '90 degree left turn',
                'legacy',
                '90 degree left turn',
                list(server.G1_JOINT_NAMES),
                frames,
                captured_at,
                'position_calibration',
                command_events=[
                    server.G1CommandEvent(
                        index=1,
                        command={'method': 'turn', 'direction': 'left', 'degrees': 90},
                        started_at=captured_at,
                        completed_at=captured_at + timedelta(milliseconds=20),
                    ),
                ],
            )

            self.assertEqual(saved['capture_type'], 'position_calibration')
            self.assertEqual(saved['frames'][1]['pose']['x'], 0.2)
            self.assertEqual(saved['command_events'][0]['command']['degrees'], 90)
            self.assertEqual(
                next(
                    recording['command_events'][0]['index']
                    for recording in server.list_robot_motion_recordings_for_user('teacher')
                    if recording['id'] == saved['id']
                ),
                1,
            )
            self.assertEqual(
                server.list_robot_motion_recordings_for_user('teacher')[0]['capture_type'],
                'position_calibration',
            )
            with self.assertRaisesRegex(HTTPException, "controller version is unsupported"):
                server.save_robot_motion_recording_for_user(
                    'teacher',
                    'Unsupported controller capture',
                    'duet',
                    'supervised movement',
                    list(server.G1_JOINT_NAMES),
                    frames,
                    captured_at,
                    'position_calibration',
                )
            with self.assertRaises(HTTPException) as raised:
                server.save_robot_motion_recording_for_user(
                    'teacher',
                    'Missing pose',
                    'legacy',
                    '',
                    list(server.G1_JOINT_NAMES),
                    [
                        frames[0],
                        server.RobotMotionRecordingFrame(time=0.1, joints=[0.1] * 23),
                    ],
                    captured_at,
                    'position_calibration',
                )
            self.assertEqual(raised.exception.status_code, 400)
            long_recording = server.save_robot_motion_recording_for_user(
                'teacher',
                'Thirty-minute position capture',
                'legacy',
                'supervised locomotion series',
                list(server.G1_JOINT_NAMES),
                [
                    frames[0],
                    server.RobotMotionRecordingFrame(
                        time=1800,
                        joints=[0.1] * 23,
                        pose=pose,
                    ),
                ],
                captured_at,
                'position_calibration',
            )
            self.assertEqual(long_recording['frames'][1]['time'], 1800)
            with self.assertRaises(HTTPException) as too_long:
                server.save_robot_motion_recording_for_user(
                    'teacher',
                    'Overlong position capture',
                    'legacy',
                    'supervised locomotion series',
                    list(server.G1_JOINT_NAMES),
                    [
                        frames[0],
                        server.RobotMotionRecordingFrame(
                            time=1800.001,
                            joints=[0.1] * 23,
                            pose=pose,
                        ),
                    ],
                    captured_at,
                    'position_calibration',
                )
            self.assertEqual(too_long.exception.status_code, 400)
            with self.assertRaises(HTTPException) as too_many:
                server.save_robot_motion_recording_for_user(
                    'teacher',
                    'Too many samples',
                    'legacy',
                    '',
                    list(server.G1_JOINT_NAMES),
                    [frames[0]] * 54002,
                    captured_at,
                    'position_calibration',
                )
            self.assertEqual(too_many.exception.status_code, 400)

    def test_low_state_recording_persists_samples_and_allows_unavailable_telemetry(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, 'DB_PATH', os.path.join(temp_dir, 'classroom.db')
        ):
            server.init_db()
            captured_at = server.datetime.now(server.timezone.utc)
            pose = server.RobotPoseSample(
                frame_id='odom',
                base_frame='pelvis',
                x=0.1,
                y=0.2,
                z=0.0,
                yaw_rad=0.4,
                timestamp=captured_at,
                age_ms=20,
                source='odometry',
            )
            sample = server.G1LowStateSample(
                timestamp=captured_at,
                age_ms=10,
                motor_count=27,
                motor_state=[
                    server.G1LowStateMotorSample(
                        index=index,
                        q=float(index),
                        dq=float(index + 1),
                        tau_est=float(index + 2),
                    )
                    for index in range(27)
                ],
                imu_state=server.G1LowStateImuSample(
                    rpy=[0.1, 0.2, 0.3],
                    gyroscope=[0.4, 0.5, 0.6],
                    accelerometer=[0.7, 0.8, 0.9],
                ),
            )
            frames = [
                server.RobotMotionRecordingFrame(
                    time=0,
                    joints=[0.0] * 23,
                    pose=pose,
                    low_state=sample,
                ),
                server.RobotMotionRecordingFrame(
                    time=0.1,
                    joints=[0.1] * 23,
                    pose=pose.model_copy(update={'x': 0.2}),
                ),
            ]
            metadata = server.G1LowStateCaptureMetadata(
                source='ros2:/uni_edu/low_state',
                status='recorded',
                sample_count=1,
                failed_polls=0,
                motor_joint_mapping=[
                    server.G1LowStateJointMapping(joint_name=name, motor_index=index)
                    for name, index in server.JOINT_MOTOR_INDICES
                ],
            )
            saved = server.save_robot_motion_recording_for_user(
                'teacher',
                'LowState capture',
                'legacy',
                'supervised movement',
                list(server.G1_JOINT_NAMES),
                frames,
                captured_at,
                'position_calibration',
                metadata,
            )

            self.assertEqual(saved['low_state_metadata']['sample_count'], 1)
            self.assertEqual(saved['frames'][0]['low_state']['motor_state'][26]['tau_est'], 28.0)
            self.assertEqual(
                server.list_robot_motion_recordings_for_user('teacher')[0]['frames'][0]['low_state']['imu_state']['rpy'],
                [0.1, 0.2, 0.3],
            )

            unavailable = server.G1LowStateCaptureMetadata(
                source='unitree_sdk2py:rt/lowstate',
                status='unavailable',
                sample_count=0,
                failed_polls=3,
                reason='No fresh LowState messages were received.',
                motor_joint_mapping=[],
            )
            unavailable_frames = [
                frames[0].model_copy(update={'low_state': None}),
                frames[1],
            ]
            unavailable_saved = server.save_robot_motion_recording_for_user(
                'teacher',
                'ROS capture without LowState',
                'legacy',
                'supervised movement',
                list(server.G1_JOINT_NAMES),
                unavailable_frames,
                captured_at,
                'position_calibration',
                unavailable,
            )
            self.assertEqual(unavailable_saved['low_state_metadata']['status'], 'unavailable')
            self.assertEqual(unavailable_saved['low_state_metadata']['motor_joint_mapping'], [])

            invalid_metadata = metadata.model_copy(update={
                'motor_joint_mapping': [],
            })
            with self.assertRaises(HTTPException) as raised:
                server.save_robot_motion_recording_for_user(
                    'teacher',
                    'Unmapped LowState capture',
                    'legacy',
                    'supervised movement',
                    list(server.G1_JOINT_NAMES),
                    frames,
                    captured_at,
                    'position_calibration',
                    invalid_metadata,
                )
            self.assertEqual(raised.exception.status_code, 400)

    def test_low_state_endpoint_is_teacher_only_and_disables_caching(self):
        response = server.Response()
        unavailable = {
            'status': 'unavailable',
            'reason': 'Waiting for Unitree telemetry.',
            'motor_joint_mapping': [],
        }
        with patch.object(server, 'robot_low_state', return_value=unavailable):
            result = server.get_robot_low_state(response, {'role': 'teacher'})

        self.assertEqual(result, unavailable)
        self.assertEqual(response.headers['Cache-Control'], 'no-store, no-cache, max-age=0')
        with self.assertRaises(HTTPException) as raised:
            server.get_robot_low_state(server.Response(), {'role': 'student'})
        self.assertEqual(raised.exception.status_code, 403)

    def test_legacy_arm_target_test_is_teacher_only_and_uses_explicit_safety_confirmations(self):
        request = server.LegacyArmTargetTestRequest(
            target_rad=[0.2, 0.3, 0.1, 0.9, 0.2, 0.2, -0.3, 0.1, 0.9, -0.2],
            confirm_robot_stationary=True,
            confirm_arm_area_clear=True,
        )
        with patch.object(server, "test_legacy_arm_targets") as test_target:
            with self.assertRaises(HTTPException) as raised:
                server.run_legacy_arm_target_test(request, {"role": "student"})
        self.assertEqual(raised.exception.status_code, 403)
        test_target.assert_not_called()

        report = {"status": "completed", "teacher_review_required": True}
        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "test_legacy_arm_targets", return_value=report
        ) as test_target, patch.object(
            server,
            "get_robot_pose",
            return_value={
                "ready": True,
                "preferred_frame": "odom",
                "poses": [{
                    "ready": True,
                    "frame_id": "odom",
                    "base_frame": "base_link",
                    "x": 0.0,
                    "y": 0.0,
                    "z": 0.8,
                    "yaw_rad": 0.0,
                    "timestamp": "2025-01-01T00:00:00Z",
                    "age_ms": 10.0,
                    "source": "tf2",
                }],
            },
        ) as get_pose, patch.object(
            server,
            "robot_low_state",
            return_value={
                "status": "available",
                "received_at": "2025-01-01T00:00:00Z",
                "age_ms": 10.0,
                "motor_state": [{"q": 0.0} for _ in range(35)],
                "motor_joint_mapping": [
                    {"joint_name": name, "motor_index": index}
                    for name, index in server.JOINT_MOTOR_INDICES
                ],
            },
        ):
            result = server.run_legacy_arm_target_test(request, {"role": "teacher"})

        self.assertEqual(result, report)
        get_pose.assert_called_once()
        test_target.assert_called_once()
        self.assertEqual(test_target.call_args.args, ([request.target_rad],))
        call_kwargs = test_target.call_args.kwargs
        self.assertTrue(callable(call_kwargs.pop("pose_provider")))
        self.assertEqual(
            call_kwargs,
            {
                "candidate_id": None,
                "catalog_id": None,
                "transition_seconds": None,
                "waist_yaw_rad_by_target": None,
                "hold_seconds": request.hold_seconds,
                "hold_seconds_by_target": None,
                "trajectory_profile": "smoothstep",
                "max_velocity_rad_s": server.DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
                "max_acceleration_rad_s2": server.DEFAULT_MAX_ACCELERATION_RAD_PER_SECOND_SQUARED,
                "max_jerk_rad_s3": server.DEFAULT_MAX_JERK_RAD_PER_SECOND_CUBED,
                "confirm_robot_stationary": True,
                "confirm_arm_area_clear": True,
                "include_recording": True,
            },
        )

    def test_sensor_status_and_discovery_are_teacher_only(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        student = client.post(
            '/api/classroom/login',
            json={'username': 'student1', 'password': 'student1'},
        ).json()
        teacher_headers = {'Authorization': 'Bearer ' + teacher['token']}
        student_headers = {'Authorization': 'Bearer ' + student['token']}
        diagnostics = {
            'lidar': {'calibration': {'ready': False}},
            'cameras': {'available': False},
        }

        with patch.object(server, '_sensor_diagnostics', return_value=diagnostics) as discover:
            status = client.get('/api/sensors/status', headers=teacher_headers)
            refreshed = client.post('/api/sensors/discover', headers=teacher_headers)
            denied = client.get('/api/sensors/status', headers=student_headers)
            anonymous = client.post('/api/sensors/discover')

        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json(), diagnostics)
        self.assertEqual(status.headers['cache-control'], 'no-store, max-age=0')
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(discover.call_count, 2)

    def test_sensor_diagnostics_integrate_independent_backend_reports(self):
        discovery = {'connection': {'method': 'unitree_ros_pointcloud', 'ready': True}}
        distance = {'ready': False, 'error': 'MID-360 calibration is unconfirmed.'}
        calibration = {'ready': False, 'status': 'unverified'}
        cameras = {
            'available': True,
            'sources': {
                'unitree': {'ready': True},
                'realsense': {'ready': False},
            },
        }

        with patch.object(server, 'discover_sensors', return_value=discovery), patch.object(
            server, 'distance_sensor_status', return_value=distance
        ), patch.object(server, 'calibration_status', return_value=calibration), patch.object(
            server, 'discover_camera_sources', return_value=cameras
        ):
            result = server._sensor_diagnostics()

        self.assertEqual(
            result,
            {
                'mapping': {
                    'mode': 'robot_localization',
                    'description': 'Robot-published localization is the active source.',
                },
                'lidar': {
                    'discovery': discovery,
                    'distance': distance,
                    'calibration': calibration,
                },
                'cameras': cameras,
            },
        )

    def test_sensor_service_operations_are_allowlisted_and_teacher_only(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        student = client.post(
            '/api/classroom/login',
            json={'username': 'student1', 'password': 'student1'},
        ).json()
        teacher_headers = {'Authorization': 'Bearer ' + teacher['token']}
        student_headers = {'Authorization': 'Bearer ' + student['token']}
        success = subprocess.CompletedProcess(
            ['systemctl'], 0, '', ''
        )

        with patch.dict(os.environ, {'G1_LIDAR_ROS_RUNTIME': 'host'}), patch.object(
            server.subprocess, 'run', return_value=success
        ) as run:
            response = client.post(
                '/api/sensors/service',
                headers=teacher_headers,
                json={'sensor_id': 'lidar_driver', 'operation': 'repair'},
            )
            denied = client.post(
                '/api/sensors/service',
                headers=student_headers,
                json={'sensor_id': 'lidar_driver', 'operation': 'stop'},
            )
            invalid = client.post(
                '/api/sensors/service',
                headers=teacher_headers,
                json={'sensor_id': 'anything.service', 'operation': 'restart'},
            )
            unsupported_camera_service = client.post(
                '/api/sensors/service',
                headers=teacher_headers,
                json={'sensor_id': 'realsense_camera', 'operation': 'restart'},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['service'], 'uni-edu-lidar-driver.service')
        self.assertEqual(run.call_args.args[0], [
            'systemctl', '--user', 'restart', 'uni-edu-lidar-driver.service'
        ])
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(unsupported_camera_service.status_code, 422)
        self.assertEqual(run.call_count, 1)
        self.assertFalse(run.call_args.kwargs.get('shell', False))

    def test_sensor_service_rejects_command_strings_and_surfaces_service_failures(self):
        client = TestClient(app)
        teacher = client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        headers = {'Authorization': 'Bearer ' + teacher['token']}
        failed = subprocess.CompletedProcess(
            ['systemctl'], 1, '', 'service failed'
        )

        with patch.object(server.subprocess, 'run', return_value=failed) as run:
            injection = client.post(
                '/api/sensors/service',
                headers=headers,
                json={
                    'sensor_id': 'lidar_driver',
                    'operation': 'restart; touch /tmp/should-not-run',
                },
            )
            failure = client.post(
                '/api/sensors/service',
                headers=headers,
                json={'sensor_id': 'lidar_driver', 'operation': 'restart'},
            )

        self.assertEqual(injection.status_code, 422)
        self.assertEqual(failure.status_code, 409)
        self.assertEqual(failure.json()['detail'], 'service failed')
        self.assertEqual(run.call_count, 1)
        self.assertEqual(
            run.call_args.args[0],
            ['systemctl', '--user', 'restart', 'uni-edu-lidar-driver.service'],
        )
        self.assertFalse(run.call_args.kwargs.get('shell', False))

    def test_classroom_login_and_queue_flow(self):
        client = TestClient(app)

        teacher = client.post('/api/classroom/login', json={'username': 'teacher', 'password': 'teacher'})
        self.assertEqual(teacher.status_code, 200)
        teacher_token = teacher.json()['token']

        student = client.post('/api/classroom/login', json={'username': 'student1', 'password': 'student1', 'role': 'student'})
        self.assertEqual(student.status_code, 200)
        student_token = student.json()['token']

        saved = client.post(
            '/api/classroom/save-code',
            headers={'Authorization': f'Bearer {student_token}'},
            json={'name': 'demo', 'code': 'print("hello")'}
        )
        self.assertEqual(saved.status_code, 200)

        submitted = client.post(
            '/api/classroom/submit-code',
            headers={'Authorization': f'Bearer {student_token}'},
            json={'name': 'demo', 'code': 'print("hello")'}
        )
        self.assertEqual(submitted.status_code, 200)

        queue = client.get('/api/classroom/queue', headers={'Authorization': f'Bearer {teacher_token}'})
        self.assertEqual(queue.status_code, 200)
        submitted_id = submitted.json()['item']['id']
        matching_items = [item for item in queue.json()['items'] if item['id'] == submitted_id]
        self.assertEqual(len(matching_items), 1)
        self.assertEqual(matching_items[0]['status'], 'queued')

    def test_teacher_can_create_student_and_view_roster(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        db_patcher = patch.object(
            server, 'DB_PATH', os.path.join(temp_dir.name, 'classroom.db')
        )
        db_patcher.start()
        self.addCleanup(db_patcher.stop)
        server.init_db()
        client = TestClient(app)

        teacher = client.post('/api/classroom/login', json={'username': 'teacher', 'password': 'teacher'})
        self.assertEqual(teacher.status_code, 200)
        teacher_token = teacher.json()['token']

        unique_username = f'newstudent_{uuid.uuid4().hex[:8]}'
        created = client.post(
            '/api/classroom/users',
            headers={'Authorization': 'Bearer ' + teacher_token},
            json={'username': unique_username, 'password': 'secret123'},
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()['user'], {'username': unique_username, 'role': 'student'})

        roster = client.get('/api/classroom/users', headers={'Authorization': f'Bearer {teacher_token}'})
        self.assertEqual(roster.status_code, 200)
        usernames = [entry['username'] for entry in roster.json()['users']]
        self.assertIn(unique_username, usernames)

    def test_static_mount_uses_backend_static_directory(self):
        static_mounts = [route for route in app.routes if hasattr(route, 'app') and route.path == '']
        self.assertTrue(static_mounts)
        mounted_dir = static_mounts[0].app.directory
        expected_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), 'static'))
        self.assertEqual(os.path.abspath(mounted_dir), expected_dir)

    def test_frontend_index_is_not_cached(self):
        response = TestClient(app).get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['cache-control'])
        self.assertIn('no-cache', response.headers['cache-control'])
        self.assertRegex(response.text, r'assets/index-[A-Za-z0-9_-]+\.js')

    def test_arm_motion_planner_route_serves_the_frontend_without_caching(self):
        response = TestClient(app).get('/arm-motion-planner')
        self.assertEqual(response.status_code, 200)
        self.assertIn('<div id="root"></div>', response.text)
        self.assertIn('no-store', response.headers['cache-control'])

    def test_teacher_arm_demo_route_serves_the_frontend_without_caching(self):
        response = TestClient(app).get('/teacher-arm-demo')
        self.assertEqual(response.status_code, 200)
        self.assertIn('<div id="root"></div>', response.text)
        self.assertIn('no-store', response.headers['cache-control'])

    def test_find_available_port_skips_busy_port(self):
        import socket

        busy_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        busy_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        busy_socket.bind(('0.0.0.0', 5199))
        busy_socket.listen(1)

        from server import find_available_port
        selected = find_available_port(5199, 5)
        self.assertNotEqual(selected, 5199)
        self.assertGreaterEqual(selected, 5199)
        busy_socket.close()

    def test_teacher_clear_queue_removes_waiting_items_and_preserves_running_job(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1", "role": "student"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={"name": "waiting", "code": "robot.stand()"},
            )
            running = server.insert_queue_item("student1", "running", "robot.stand()")
            server.set_queue_item_status(running["id"], "running")

            cleared = client.post("/api/classroom/clear-queue", headers=teacher_headers)

            self.assertEqual(cleared.status_code, 200)
            self.assertEqual(cleared.json()["deleted"], 1)
            self.assertEqual(
                [item["id"] for item in cleared.json()["remaining"]],
                [running["id"]],
            )
            forbidden = client.post("/api/classroom/clear-queue", headers=student_headers)
            self.assertEqual(forbidden.status_code, 403)

    def test_run_next_dispatches_queued_program_to_robot_executor(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1", "role": "student"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            code = "robot.walktime(0.5)"
            submission = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={"name": "robot-motion", "code": code},
            ).json()["item"]

            with patch.object(
                server,
                "execute_robot_program",
                return_value={"status": "completed", "commandsExecuted": 1},
            ) as execute:
                response = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": submission["id"]},
                )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["item"]["status"], "completed")
            self.assertEqual(response.json()["process"]["commandsExecuted"], 1)
            execute.assert_called_once_with(
                code,
                arm_motion_provider=ANY,
                safe_mode=False,
                safe_mode_stop_margin_m=server.SAFE_MODE_STOP_MARGIN_METERS,
                heading_correction_mode="imu_assisted",
            )

    def test_run_next_allows_teacher_to_repeat_completed_queue_item(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1", "role": "student"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            submission = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={"name": "repeatable-command", "code": "robot.stand()"},
            ).json()["item"]

            with patch.object(server, "ensure_sdk_motion_available"), patch.object(
                server,
                "execute_robot_program",
                return_value={"status": "completed", "commandsExecuted": 1},
            ) as execute:
                first_run = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": submission["id"]},
                )
                second_run = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": submission["id"]},
                )
                server.set_queue_item_status(submission["id"], "paused")
                paused_retry = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": submission["id"]},
                )
                server.set_queue_item_status(submission["id"], "failed")
                failed_retry = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": submission["id"]},
                )

        self.assertEqual(first_run.status_code, 200)
        self.assertEqual(second_run.status_code, 200)
        self.assertEqual(paused_retry.status_code, 200)
        self.assertEqual(failed_retry.status_code, 200)
        self.assertEqual(first_run.json()["item"]["status"], "completed")
        self.assertEqual(second_run.json()["item"]["status"], "completed")
        self.assertEqual(paused_retry.json()["item"]["status"], "completed")
        self.assertEqual(failed_retry.json()["item"]["status"], "completed")
        self.assertEqual(execute.call_count, 4)

    def test_run_next_dispatches_each_project_planner_mode_to_its_executor(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            base_request = {
                "planner_label": "mode-dispatch-test",
                "planner_waypoints": [{"x": 0, "y": 0}, {"x": 1, "y": 0}],
                "route_variants": {"initial": "robot.walktime(1)"},
                "selected_variant": "initial",
            }
            navigation = {
                "map_id": "classroom",
                "version": "v1",
                "frame_id": "map",
                "planner_mode": "live",
                "waypoints": [{"x": 0, "y": 0}, {"x": 1, "y": 0}],
            }

            manual_item = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={
                    "name": "manual-planner",
                    "code": "robot.walktime(1)",
                    "planner_request": {**base_request, "planner_mode": "manual"},
                },
            ).json()["item"]
            with patch.object(server, "ensure_sdk_motion_available"), patch.object(
                server,
                "execute_robot_program",
                return_value={"status": "completed", "commandsExecuted": 1},
            ) as execute_manual:
                manual_result = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": manual_item["id"]},
                )
            execute_manual.assert_called_once_with(
                "robot.walktime(1)",
                arm_motion_provider=ANY,
                safe_mode=False,
                safe_mode_stop_margin_m=server.SAFE_MODE_STOP_MARGIN_METERS,
                heading_correction_mode="imu_assisted",
            )
            self.assertEqual(manual_result.status_code, 200)
            self.assertEqual(manual_result.json()["status"], "completed")

            corrected_item = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={
                    "name": "sensor-corrected-planner",
                    "code": "robot.walktime(1)",
                    "planner_request": {**base_request, "planner_mode": "sensor_corrected"},
                },
            ).json()["item"]
            corrected = {
                "status": "completed",
                "correctedCode": "robot.walktime(1.1)",
                "checkpoints": [{"error_m": 0.1}],
            }
            with patch.object(
                server, "run_checkpointed_planner", return_value=corrected
            ) as execute_corrected, patch.object(
                server,
                "save_unique_project_for_user",
                return_value={"name": "sensor-corrected-planner"},
            ):
                corrected_result = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": corrected_item["id"]},
                )
            execute_corrected.assert_called_once()
            self.assertEqual(corrected_result.status_code, 200)
            self.assertEqual(corrected_result.json()["status"], "completed")

            autonomous_item = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={
                    "name": "autonomous-planner",
                    "code": "",
                    "planner_request": {
                        **base_request,
                        "planner_mode": "autonomous",
                        "navigation": navigation,
                    },
                },
            ).json()["item"]
            operation = {"operation_id": "12345678-1234-1234-1234-123456789abc", "status": "accepted"}
            with patch.object(server, "start_navigation", return_value=operation) as execute_autonomous:
                autonomous_result = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": autonomous_item["id"]},
                )
            execute_autonomous.assert_called_once()
            self.assertEqual(
                execute_autonomous.call_args.args[0].planner_mode,
                "live",
            )
            self.assertEqual(autonomous_result.status_code, 200)
            self.assertEqual(autonomous_result.json()["status"], "running")

    def test_autonomous_planner_request_rejects_static_nav2_mode(self):
        with self.assertRaisesRegex(HTTPException, "require Live adaptive Nav2"):
            server._validated_planner_request({
                "planner_mode": "autonomous",
                "planner_waypoints": [],
                "route_variants": {},
                "selected_variant": "initial",
                "navigation": {
                    "map_id": "classroom",
                    "version": "v1",
                    "frame_id": "map",
                    "planner_mode": "static",
                    "waypoints": [{"x": 0, "y": 0}],
                },
            })

    def test_run_next_keeps_program_queued_when_robot_is_not_ready(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1", "role": "student"},
            ).json()
            teacher_headers = {"Authorization": f"Bearer {teacher['token']}"}
            student_headers = {"Authorization": f"Bearer {student['token']}"}
            submission = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={"name": "retry-after-connect", "code": "robot.walk(1)"},
            ).json()["item"]

            with patch.object(
                server,
                "execute_robot_program",
                side_effect=HTTPException(status_code=409, detail="Connect the G1 SDK first."),
            ):
                response = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": submission["id"]},
                )

            self.assertEqual(response.status_code, 409)
            items = client.get(
                "/api/classroom/queue",
                headers=teacher_headers,
            ).json()["items"]
            self.assertEqual(items[0]["id"], submission["id"])
            self.assertEqual(items[0]["status"], "queued")

    def test_run_next_requires_the_exact_teacher_reviewed_queue_item_id(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            server, "DB_PATH", os.path.join(temp_dir, "classroom.db")
        ):
            server.init_db()
            client = TestClient(app)
            teacher = client.post(
                "/api/classroom/login",
                json={"username": "teacher", "password": "teacher"},
            ).json()
            student = client.post(
                "/api/classroom/login",
                json={"username": "student1", "password": "student1"},
            ).json()
            teacher_headers = {"Authorization": "Bearer " + teacher["token"]}
            student_headers = {"Authorization": "Bearer " + student["token"]}
            submission = client.post(
                "/api/classroom/submit-code",
                headers=student_headers,
                json={"name": "reviewed-code", "code": "robot.walktime(1)"},
            ).json()["item"]

            with patch.object(server, "execute_robot_program") as execute:
                response = client.post(
                    "/api/classroom/run-next",
                    headers=teacher_headers,
                    json={"item_id": "not-the-reviewed-request"},
                )
            queued_items = server.list_queue_items()

        self.assertEqual(response.status_code, 404)
        execute.assert_not_called()
        self.assertEqual(queued_items[0]["id"], submission["id"])
        self.assertEqual(queued_items[0]["status"], "queued")


class NavigationMotionControlTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patcher = patch.object(
            server, "DB_PATH", os.path.join(self.temp_dir.name, "classroom.db")
        )
        self.db_patcher.start()
        server.init_db()
        self.client = TestClient(app)
        self.gates = patch.dict(
            os.environ,
            {
                "G1_NAV_EXECUTION_ENABLED": "1",
                "G1_NAV_CMD_VEL_BRIDGE_VERIFIED": "1",
                "G1_NAV_CONTROLLER_OWNERSHIP_CONFIRMED": "1",
                "G1_NAV_LOCOMOTION_OWNER": "nav2_via_active_backend_controller",
                "G1_NAV_BRIDGE_TOKEN": "a sufficiently long shared gateway secret",
            },
        )
        self.gates.start()

    def tearDown(self):
        self.gates.stop()
        self.db_patcher.stop()
        self.temp_dir.cleanup()

    def test_navigation_uses_only_a_ready_idle_legacy_sdk(self):
        sdk = {"sdkAvailable": True, "running": False}
        with patch.object(server, "robot_status", return_value=sdk):
            self.assertEqual(server._select_navigation_controller_mode(), "legacy")

        with patch.object(server, "robot_status", return_value={"sdkAvailable": False, "running": False}), \
                self.assertRaisesRegex(HTTPException, "Legacy SDK is not ready"):
            server._select_navigation_controller_mode()

        with patch.object(server, "robot_status", return_value={"sdkAvailable": True, "running": True}), \
                self.assertRaisesRegex(HTTPException, "already owns locomotion"):
            server._select_navigation_controller_mode()
        with self.assertRaisesRegex(HTTPException, "reservation is invalid"):
            server._reserve_navigation_motion(str(uuid.uuid4()), "route", "duet")

    def test_velocity_endpoint_is_operation_bound_authenticated_and_bounded(self):
        operation_id = str(uuid.uuid4())
        server.save_navigation_operation(
            {"operation_id": operation_id, "status": "running"},
            "teacher",
            {},
        )
        server._reserve_navigation_motion(operation_id, "route", "legacy")
        headers = {"Authorization": "Bearer a sufficiently long shared gateway secret"}
        with patch.object(server, "_verify_pinned_navigation_mode") as verify, \
                patch.object(
                    server, "navigation_set_velocity",
                    return_value={"status": "accepted", "lease_seconds": 0.25},
                ) as sdk_move:
            response = self.client.post(
                f"/api/internal/navigation-motion/{operation_id}/velocity",
                headers=headers,
                json={"vx": 0.1, "vy": 0.0, "vyaw": -0.2},
            )
            unauthenticated = self.client.post(
                f"/api/internal/navigation-motion/{operation_id}/velocity",
                json={"vx": 0.1, "vy": 0.0, "vyaw": 0.0},
            )
            out_of_bounds = self.client.post(
                f"/api/internal/navigation-motion/{operation_id}/velocity",
                headers=headers,
                json={"vx": 0.21, "vy": 0.0, "vyaw": 0.0},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["controller_mode"], "legacy")
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(out_of_bounds.status_code, 422)
        verify.assert_called_once_with("legacy")
        sdk_move.assert_called_once_with(0.1, -0.2)

    def test_failed_stop_latches_motion_and_blocks_future_reservations(self):
        operation_id = str(uuid.uuid4())
        server.save_navigation_operation(
            {"operation_id": operation_id, "status": "running"}, "teacher", {}
        )
        server._reserve_navigation_motion(operation_id, "route", "legacy")
        with patch.object(server, "_verify_navigation_stop_owner"), patch.object(
            server, "stop_navigation_velocity", side_effect=RuntimeError("stop timeout")
        ):
            with self.assertRaisesRegex(HTTPException, "motion is latched"):
                server._stop_navigation_motion(operation_id, reason="test")
        self.assertEqual(server._navigation_motion_pin()["state"], "latched")
        with self.assertRaisesRegex(HTTPException, "latched"):
            server._reserve_navigation_motion(str(uuid.uuid4()), "route", "legacy")

    def test_rejected_navigation_operation_releases_stopped_motion_reservation(self):
        operation_id = str(uuid.uuid4())
        server.save_navigation_operation(
            {"operation_id": operation_id, "status": "rejected"}, "teacher", {}
        )
        server._reserve_navigation_motion(operation_id, "route", "legacy")
        server._set_navigation_motion_state(operation_id, "stopped")

        next_operation_id = str(uuid.uuid4())
        server.save_navigation_operation(
            {"operation_id": next_operation_id, "status": "running"}, "teacher", {}
        )
        server._reserve_navigation_motion(next_operation_id, "route", "legacy")

        self.assertEqual(server._navigation_motion_pin()["operation_id"], next_operation_id)



class AccountManagementTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patcher = patch.object(
            server, 'DB_PATH', os.path.join(self.temp_dir.name, 'classroom.db')
        )
        self.db_patcher.start()
        server.SESSION_TOKENS.clear()
        server.init_db()
        self.client = TestClient(app)
        self.teacher = self.client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        self.teacher_headers = {'Authorization': 'Bearer ' + self.teacher['token']}

    def tearDown(self):
        self.db_patcher.stop()
        self.temp_dir.cleanup()

    def create_student(self, username='class_student', role='student'):
        return self.client.post(
            '/api/classroom/users',
            headers=self.teacher_headers,
            json={'username': username, 'password': 'long-enough-password', 'role': role},
        )

    def test_accounts_api_is_teacher_only_and_public_registration_creates_students_only(self):
        student_created = self.create_student('managed_student')
        self.assertEqual(student_created.status_code, 201)
        student = self.client.post(
            '/api/classroom/login',
            json={'username': 'managed_student', 'password': 'long-enough-password'},
        ).json()
        student_headers = {'Authorization': 'Bearer ' + student['token']}

        self.assertEqual(self.client.get('/api/classroom/users').status_code, 401)
        self.assertEqual(self.client.get('/api/classroom/users', headers=student_headers).status_code, 403)
        self.assertEqual(
            self.client.post(
                '/api/classroom/users',
                headers=student_headers,
                json={'username': 'no_admin', 'password': 'long-enough-password', 'role': 'teacher'},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete('/api/classroom/users/managed_student', headers=student_headers).status_code,
            403,
        )
        registration = self.client.post(
            '/api/classroom/register',
            json={
                'username': 'self_registered',
                'password': 'long-enough-password',
                'role': 'teacher',
            },
        )
        self.assertEqual(registration.status_code, 201)
        self.assertEqual(
            registration.json()['user'],
            {'username': 'self_registered', 'role': 'student'},
        )
        self.assertEqual(
            self.client.get(
                '/api/classroom/me',
                headers={'Authorization': 'Bearer ' + registration.json()['token']},
            ).json()['user']['role'],
            'student',
        )

    def test_public_registration_validates_credentials_and_duplicate_username(self):
        invalid_username = self.client.post(
            '/api/classroom/register',
            json={'username': 'ab', 'password': 'long-enough-password'},
        )
        invalid_password = self.client.post(
            '/api/classroom/register',
            json={'username': 'new_student', 'password': 'short'},
        )
        self.assertEqual(invalid_username.status_code, 400)
        self.assertEqual(invalid_password.status_code, 400)

        first = self.client.post(
            '/api/classroom/register',
            json={'username': 'new_student', 'password': 'long-enough-password'},
        )
        duplicate = self.client.post(
            '/api/classroom/register',
            json={'username': 'new_student', 'password': 'long-enough-password'},
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(duplicate.status_code, 409)

    def test_creation_validates_username_password_and_duplicate(self):
        for username, password in (
            ('ab', 'long-enough-password'),
            ('invalid name', 'long-enough-password'),
            ('student_ok', 'short'),
            ('student_ok', '        '),
        ):
            response = self.client.post(
                '/api/classroom/users',
                headers=self.teacher_headers,
                json={'username': username, 'password': password},
            )
            self.assertEqual(response.status_code, 400)

        created = self.create_student('student_ok')
        duplicate = self.create_student('student_ok')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()['user'], {'username': 'student_ok', 'role': 'student'})
        self.assertEqual(duplicate.status_code, 409)

    def test_teacher_can_create_teacher_accounts_but_cannot_assign_other_roles(self):
        created = self.create_student('assistant_teacher', role='teacher')
        invalid_role = self.client.post(
            '/api/classroom/users',
            headers=self.teacher_headers,
            json={
                'username': 'invalid_role',
                'password': 'long-enough-password',
                'role': 'admin',
            },
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()['user'], {'username': 'assistant_teacher', 'role': 'teacher'})
        self.assertEqual(invalid_role.status_code, 400)
        teacher_login = self.client.post(
            '/api/classroom/login',
            json={'username': 'assistant_teacher', 'password': 'long-enough-password'},
        )
        self.assertEqual(teacher_login.status_code, 200)
        self.assertEqual(teacher_login.json()['user']['role'], 'teacher')

    def create_class_group(self, size=25, name=''):
        return self.client.post(
            '/api/classroom/groups',
            headers=self.teacher_headers,
            json={'size': size, 'name': name},
        )

    def test_class_groups_use_sequential_names_and_persistent_numeric_passwords(self):
        first = self.create_class_group(size=25, name='Room A')
        second = self.create_class_group(size=25)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        first_group = first.json()['group']
        second_group = second.json()['group']
        self.assertEqual((first_group['group_number'], first_group['name']), (1, 'Room A'))
        self.assertEqual((second_group['group_number'], second_group['name']), (2, 'Class 2'))
        self.assertEqual(
            [account['username'] for account in first_group['accounts']],
            [f'1{number:02d}' for number in range(1, 26)],
        )
        self.assertEqual(
            [account['username'] for account in second_group['accounts']],
            [f'2{number:02d}' for number in range(1, 26)],
        )
        first_passwords = [account['password'] for account in first_group['accounts']]
        second_passwords = [account['password'] for account in second_group['accounts']]
        self.assertTrue(all(re.fullmatch(r'\d{8}', password) for password in first_passwords))
        self.assertGreater(len(set(first_passwords)), 1)
        self.assertEqual(first_passwords, second_passwords)

        renamed = self.client.put(
            '/api/classroom/groups/2',
            headers=self.teacher_headers,
            json={'name': 'Room B'},
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()['name'], 'Room B')
        listed = self.client.get('/api/classroom/groups', headers=self.teacher_headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([group['name'] for group in listed.json()['groups']], ['Room A', 'Room B'])

        student_token = self.client.post(
            '/api/classroom/login',
            json={'username': 'student1', 'password': 'student1'},
        ).json()['token']
        self.assertEqual(
            self.client.get(
                '/api/classroom/groups',
                headers={'Authorization': 'Bearer ' + student_token},
            ).status_code,
            403,
        )

    def test_clear_class_data_is_scoped_and_preserves_accounts_and_passwords(self):
        first = self.create_class_group(size=2, name='First')
        second = self.create_class_group(size=2, name='Second')
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        first_account = first.json()['group']['accounts'][0]
        second_account = second.json()['group']['accounts'][0]
        first_login = self.client.post(
            '/api/classroom/login',
            json={'username': first_account['username'], 'password': first_account['password']},
        ).json()
        second_login = self.client.post(
            '/api/classroom/login',
            json={'username': second_account['username'], 'password': second_account['password']},
        ).json()
        server.upsert_program(first_account['username'], 'class_one_work', 'robot.stand()')
        server.upsert_program(second_account['username'], 'class_two_work', 'robot.stand()')
        server.insert_queue_item(first_account['username'], 'active_class_submission', 'robot.stand()')
        conn = server.get_db_connection()
        conn.execute(
            "UPDATE queue SET status = 'running' WHERE student = ?",
            (first_account['username'],),
        )
        conn.commit()
        conn.close()
        blocked = self.client.post(
            '/api/classroom/groups/1/clear-data',
            headers=self.teacher_headers,
        )
        self.assertEqual(blocked.status_code, 409)
        conn = server.get_db_connection()
        conn.execute(
            "UPDATE queue SET status = 'submitted' WHERE student = ?",
            (first_account['username'],),
        )
        conn.commit()
        conn.close()

        cleared = self.client.post(
            '/api/classroom/groups/1/clear-data',
            headers=self.teacher_headers,
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()['accounts'], 2)
        self.assertEqual(
            self.client.get(
                '/api/classroom/me',
                headers={'Authorization': 'Bearer ' + first_login['token']},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                '/api/classroom/login',
                json={'username': first_account['username'], 'password': first_account['password']},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                '/api/classroom/me',
                headers={'Authorization': 'Bearer ' + second_login['token']},
            ).status_code,
            200,
        )
        conn = server.get_db_connection()
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) FROM programs WHERE username = ?",
                (first_account['username'],),
            ).fetchone()[0],
            0,
        )
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) FROM programs WHERE username = ?",
                (second_account['username'],),
            ).fetchone()[0],
            1,
        )
        conn.close()

    def test_deleting_and_recreating_class_reuses_account_slot_passwords(self):
        first = self.create_class_group(size=3)
        original_accounts = first.json()['group']['accounts']
        deleted = self.client.delete(
            '/api/classroom/groups/1',
            headers=self.teacher_headers,
        )
        self.assertEqual(deleted.status_code, 200)
        recreated = self.create_class_group(size=3)
        self.assertEqual(recreated.status_code, 200)
        recreated_accounts = recreated.json()['group']['accounts']
        self.assertEqual(
            [(account['username'], account['password']) for account in original_accounts],
            [(account['username'], account['password']) for account in recreated_accounts],
        )

    def test_legacy_guest_accounts_migrate_to_class_one_with_saved_data(self):
        conn = server.get_db_connection()
        conn.executemany(
            "INSERT INTO users (username, password, role) VALUES (?, '12345678', 'student')",
            [('001',), ('025',)],
        )
        conn.commit()
        conn.close()
        server.upsert_program('001', 'legacy_work', 'robot.stand()')

        groups = self.client.get('/api/classroom/groups', headers=self.teacher_headers)
        self.assertEqual(groups.status_code, 200)
        migrated = groups.json()['groups']
        self.assertEqual(len(migrated), 2)
        self.assertEqual(migrated[0]['group_number'], 1)
        self.assertEqual(
            [account['username'] for account in migrated[0]['accounts']],
            [f'1{number:02d}' for number in range(1, 26)],
        )
        self.assertTrue(all(re.fullmatch(r'\d{8}', account['password']) for account in migrated[0]['accounts']))
        self.assertEqual(
            [account['username'] for account in migrated[1]['accounts']],
            [f'2{number:02d}' for number in range(1, 26)],
        )
        self.assertEqual(
            [account['password'] for account in migrated[0]['accounts']],
            [account['password'] for account in migrated[1]['accounts']],
        )
        self.assertEqual(
            self.client.post(
                '/api/classroom/login',
                json={
                    'username': '101',
                    'password': next(account['password'] for account in migrated[0]['accounts'] if account['username'] == '101'),
                },
            ).status_code,
            200,
        )
        conn = server.get_db_connection()
        self.assertIsNone(conn.execute("SELECT 1 FROM users WHERE username = '001'").fetchone())
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM programs WHERE username = '101' AND name = 'legacy_work'").fetchone()[0],
            1,
        )
        conn.close()

    def test_class_group_creation_validates_size(self):
        for size in (0, 100):
            response = self.create_class_group(size=size)
            self.assertEqual(response.status_code, 400)

    def test_delete_cleans_owned_data_revokes_sessions_and_preserves_shared_map(self):
        self.assertEqual(self.create_student('remove_me').status_code, 201)
        student = self.client.post(
            '/api/classroom/login',
            json={'username': 'remove_me', 'password': 'long-enough-password'},
        ).json()
        server.upsert_program('remove_me', 'saved', 'robot.stand()')
        server.save_project_for_user(
            'remove_me',
            {'name': 'project', 'sceneObjects': [], 'plannerWaypoints': [], 'generatedCode': ''},
        )
        server.insert_queue_item('remove_me', 'submitted', 'robot.stand()')
        conn = server.get_db_connection()
        conn.execute(
            "INSERT INTO navigation_operations (operation_id, status, username, route, updated_at) "
            "VALUES ('nav-done', 'completed', 'remove_me', '{}', 'now')"
        )
        conn.execute(
            "INSERT INTO lidar_scans (job_id, status, username, updated_at) "
            "VALUES ('scan-done', 'completed', 'remove_me', 'now')"
        )
        conn.execute(
            "INSERT INTO shared_lidar_map (id, map_snapshot, pointcloud, published_by, published_at) "
            "VALUES (1, '{}', X'01', 'remove_me', 'now')"
        )
        conn.commit()
        conn.close()

        deleted = self.client.delete(
            '/api/classroom/users/remove_me',
            headers=self.teacher_headers,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(
            self.client.get(
                '/api/classroom/me',
                headers={'Authorization': 'Bearer ' + student['token']},
            ).status_code,
            401,
        )
        conn = server.get_db_connection()
        for table, column in (
            ('users', 'username'),
            ('programs', 'username'),
            ('projects', 'username'),
            ('queue', 'student'),
            ('navigation_operations', 'username'),
            ('lidar_scans', 'username'),
        ):
            self.assertEqual(
                conn.execute(f'SELECT COUNT(*) FROM {table} WHERE {column} = ?', ('remove_me',)).fetchone()[0],
                0,
            )
        self.assertEqual(
            conn.execute('SELECT published_by FROM shared_lidar_map WHERE id = 1').fetchone()[0],
            'deleted account',
        )
        conn.close()

    def test_delete_protects_current_and_last_teacher_and_live_queue_work(self):
        current_account = self.client.delete(
            '/api/classroom/users/teacher',
            headers=self.teacher_headers,
        )
        self.assertEqual(current_account.status_code, 409)
        self.assertIn('currently using', current_account.json()['detail'])

        with self.assertRaises(HTTPException) as last_teacher:
            server.delete_user_account('teacher', 'another_teacher')
        self.assertIn('last teacher', last_teacher.exception.detail)

        self.assertEqual(self.create_student('busy_student').status_code, 201)
        running = server.insert_queue_item('busy_student', 'running', 'robot.stand()')
        server.set_queue_item_status(running['id'], 'running')
        blocked = self.client.delete(
            '/api/classroom/users/busy_student',
            headers=self.teacher_headers,
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIsNotNone(server.get_user_by_username('busy_student'))

        conn = server.get_db_connection()
        conn.execute(
            "INSERT INTO lidar_scans (job_id, status, username, updated_at) "
            "VALUES ('scan-live', 'scanning', 'busy_student', 'now')"
        )
        conn.commit()
        conn.close()
        server.set_queue_item_status(running['id'], 'completed')
        blocked_scan = self.client.delete(
            '/api/classroom/users/busy_student',
            headers=self.teacher_headers,
        )
        self.assertEqual(blocked_scan.status_code, 409)
        self.assertIsNotNone(server.get_user_by_username('busy_student'))


class ProjectLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patcher = patch.object(
            server, 'DB_PATH', os.path.join(self.temp_dir.name, 'classroom.db')
        )
        self.db_patcher.start()
        server.SESSION_TOKENS.clear()
        server.init_db()
        self.client = TestClient(app)
        teacher = self.client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        self.teacher_headers = {'Authorization': 'Bearer ' + teacher['token']}
        self.client.post(
            '/api/classroom/users',
            headers=self.teacher_headers,
            json={'username': 'project_student', 'password': 'long-enough-password'},
        )
        student = self.client.post(
            '/api/classroom/login',
            json={'username': 'project_student', 'password': 'long-enough-password'},
        ).json()
        self.student_headers = {'Authorization': 'Bearer ' + student['token']}

    def tearDown(self):
        self.db_patcher.stop()
        self.temp_dir.cleanup()

    def test_all_authenticated_users_can_list_and_open_shared_projects(self):
        server.save_project_for_user(
            'project_student',
            {'name': 'student-route', 'generatedCode': 'robot.stand()'},
        )
        server.save_project_for_user(
            'teacher',
            {'name': 'teacher-route', 'generatedCode': 'robot.walktime(1)'},
        )

        for headers in (self.teacher_headers, self.student_headers):
            response = self.client.get('/api/classroom/projects', headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                {(project['username'], project['name']) for project in response.json()['projects']},
                {('project_student', 'student-route'), ('teacher', 'teacher-route')},
            )

        opened = self.client.get(
            '/api/classroom/project',
            params={'owner': 'project_student', 'name': 'student-route'},
            headers=self.teacher_headers,
        )
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.json()['project']['username'], 'project_student')
        self.assertEqual(opened.json()['project']['generatedCode'], 'robot.stand()')

    def test_only_teachers_can_rename_or_delete_any_owner_project(self):
        server.save_project_for_user(
            'project_student',
            {
                'name': 'student-route',
                'generatedCode': 'robot.walktime(1)',
                'plannerMode': 'sensor_corrected',
                'plannerLabel': 'student-route',
                'plannerVariants': {'initial': 'robot.walktime(0.5)', 'corrected': 'robot.walktime(1)'},
            },
        )
        rename_request = {
            'owner': 'project_student',
            'name': 'student-route',
            'new_name': 'reviewed-route',
        }
        self.assertEqual(
            self.client.post(
                '/api/classroom/project/rename',
                json=rename_request,
                headers=self.student_headers,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                '/api/classroom/project/delete',
                json={'owner': 'project_student', 'name': 'student-route'},
                headers=self.student_headers,
            ).status_code,
            403,
        )
        renamed = self.client.post(
            '/api/classroom/project/rename',
            json=rename_request,
            headers=self.teacher_headers,
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()['project']['name'], 'reviewed-route')
        self.assertEqual(renamed.json()['project']['plannerLabel'], 'reviewed-route')
        self.assertEqual(renamed.json()['project']['plannerVariants']['initial'], 'robot.walktime(0.5)')
        deleted = self.client.post(
            '/api/classroom/project/delete',
            json={'owner': 'project_student', 'name': 'reviewed-route'},
            headers=self.teacher_headers,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(server.list_all_projects(), [])

    def test_execution_project_names_are_unique_and_never_overwrite(self):
        original = server.save_unique_project_for_user(
            'project_student',
            {'name': 'Sensor-corrected route', 'generatedCode': 'robot.walktime(1)'},
        )
        second = server.save_unique_project_for_user(
            'project_student',
            {'name': 'Sensor-corrected route', 'generatedCode': 'robot.walktime(2)'},
        )

        self.assertEqual(original['name'], 'Sensor-corrected route')
        self.assertEqual(second['name'], 'Sensor-corrected route (2)')
        self.assertEqual(
            server.get_project_for_user('project_student', original['name'])['generatedCode'],
            'robot.walktime(1)',
        )

    def test_direct_execution_save_preserves_mode_two_original_and_corrected_routes(self):
        payload = {
            'name': 'checkpoint route',
            'sceneObjects': [{'id': 'box-1'}],
            'plannerWaypoints': [{'x': 0, 'y': 0}, {'x': 1, 'y': 0}],
            'generatedCode': 'robot.walktime(1.2)',
            'plannerMode': 'sensor_corrected',
            'plannerLabel': 'checkpoint route',
            'plannerVariants': {
                'initial': 'robot.walktime(1)',
                'corrected': 'robot.walktime(1.2)',
                'final': 'robot.walktime(1.2)',
            },
            'selectedPlannerVariant': 'corrected',
        }
        denied = self.client.post(
            '/api/classroom/project/save-execution',
            headers=self.student_headers,
            json=payload,
        )
        self.assertEqual(denied.status_code, 403)

        first = self.client.post(
            '/api/classroom/project/save-execution',
            headers=self.teacher_headers,
            json=payload,
        )
        second = self.client.post(
            '/api/classroom/project/save-execution',
            headers=self.teacher_headers,
            json=payload,
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()['project']['plannerVariants']['initial'], 'robot.walktime(1)')
        self.assertEqual(first.json()['project']['plannerVariants']['corrected'], 'robot.walktime(1.2)')
        self.assertEqual(second.json()['project']['name'], 'checkpoint route (2)')

    def test_direct_mode_three_execution_save_has_no_original_variant(self):
        response = self.client.post(
            '/api/classroom/project/save-execution',
            headers=self.teacher_headers,
            json={
                'name': 'autonomous route',
                'plannerWaypoints': [{'x': 0, 'y': 0}, {'x': 1, 'y': 0}],
                'generatedCode': 'robot.stand()\nrobot.walktime(2.5)\nrobot.stand()',
                'plannerMode': 'autonomous',
                'plannerLabel': 'autonomous route',
                'plannerVariants': {
                    'corrected': 'robot.stand()\nrobot.walktime(2.5)\nrobot.stand()',
                    'final': 'robot.stand()\nrobot.walktime(2.5)\nrobot.stand()',
                },
                'selectedPlannerVariant': 'final',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('initial', response.json()['project']['plannerVariants'])


class NavigationHomeTests(unittest.TestCase):
    @staticmethod
    def map_snapshot(map_id='classroom', version='v4', frame_id='map'):
        width = 100
        height = 100
        data = [0] * (width * height)
        for column in range(width):
            data[column] = 100
            data[(height - 1) * width + column] = 100
        for row in range(height):
            data[row * width] = 100
            data[row * width + width - 1] = 100
        for row, column in (
            (20, 15), (21, 15), (20, 16),
            (34, 24), (35, 24), (36, 24), (36, 25),
            (63, 70), (64, 70), (65, 70), (65, 71), (65, 72),
        ):
            data[row * width + column] = 100
        return {
            'ready': True,
            'map': {
                'map_id': map_id,
                'version': version,
                'frame_id': frame_id,
                'resolution_m': 0.1,
                'width': width,
                'height': height,
                'origin': {'x': -5.0, 'y': -5.0, 'yaw_rad': 0.0},
                'updated_at': '2026-10-29T00:00:00+00:00',
            },
            'data': data,
        }

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patcher = patch.object(
            server, 'DB_PATH', os.path.join(self.temp_dir.name, 'classroom.db')
        )
        self.db_patcher.start()
        server.SESSION_TOKENS.clear()
        server.init_db()
        self.client = TestClient(app)
        teacher = self.client.post(
            '/api/classroom/login',
            json={'username': 'teacher', 'password': 'teacher'},
        ).json()
        student = self.client.post(
            '/api/classroom/login',
            json={'username': 'student1', 'password': 'student1'},
        ).json()
        self.teacher_headers = {'Authorization': 'Bearer ' + teacher['token']}
        self.student_headers = {'Authorization': 'Bearer ' + student['token']}

    def tearDown(self):
        self.db_patcher.stop()
        self.temp_dir.cleanup()

    def test_existing_navigation_home_table_migrates_without_invented_reference(self):
        legacy_path = os.path.join(self.temp_dir.name, 'legacy-classroom.db')
        with patch.object(server, 'DB_PATH', legacy_path):
            connection = sqlite3.connect(legacy_path)
            connection.execute(
                """
                CREATE TABLE navigation_home (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    map_id TEXT NOT NULL,
                    map_version TEXT NOT NULL,
                    frame_id TEXT NOT NULL,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    yaw_rad REAL NOT NULL,
                    set_by TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "INSERT INTO navigation_home VALUES (1, 'classroom', 'v4', 'map', 1, 2, 0, 'teacher', '2026-10-28T00:00:00+00:00')"
            )
            connection.commit()
            connection.close()

            server.init_db()
            home = server.get_navigation_home(include_reference=True)
            migrated_connection = server.get_db_connection()
            columns = {
                row['name']
                for row in migrated_connection.execute('PRAGMA table_info(navigation_home)').fetchall()
            }
            migrated_connection.close()

        self.assertIn('reference_map', columns)
        self.assertIsNone(home['reference_map'])

    def test_teacher_captures_fresh_shared_origin_and_students_can_read_it(self):
        reference_snapshot = self.map_snapshot()
        status = {
            'ready': True,
            'motionReady': True,
            'map': reference_snapshot['map'],
            'localization': {
                'ready': True,
                'frame_id': 'map',
                'pose': {'x': 2.5, 'y': -1.25, 'yaw_rad': 1.1},
            },
        }
        with patch.object(server, 'active_navigation_operation', return_value=None), patch.object(
            server, 'active_lidar_scan', return_value=None
        ), patch.object(server, 'robot_status', return_value={'running': False}), patch.object(
            server, 'navigation_bridge_status', return_value=status
        ), patch.object(
            server, 'navigation_map_snapshot', return_value=reference_snapshot
        ):
            captured = self.client.post('/api/navigation/home', headers=self.teacher_headers)
        student_read = self.client.get('/api/navigation/home', headers=self.student_headers)
        denied_set = self.client.post('/api/navigation/home', headers=self.student_headers)
        denied_return = self.client.post('/api/navigation/home/return', headers=self.student_headers)

        self.assertEqual(captured.status_code, 200)
        self.assertEqual(captured.json()['home']['map_version'], 'v4')
        self.assertEqual(captured.json()['home']['x'], 2.5)
        self.assertEqual(captured.json()['home']['y'], -1.25)
        self.assertEqual(captured.json()['home']['yaw_rad'], 1.1)
        self.assertEqual(student_read.json()['home'], captured.json()['home'])
        self.assertEqual(denied_set.status_code, 403)
        self.assertEqual(denied_return.status_code, 403)

    def test_return_home_uses_live_nav_and_accepts_newer_version_same_identity(self):
        reference_snapshot = self.map_snapshot()
        server.save_navigation_home(
            {
                'map_id': 'classroom',
                'map_version': 'v4',
                'frame_id': 'map',
                'x': 2.5,
                'y': -1.25,
                'yaw_rad': 1.1,
                'reference_map': server._pack_navigation_home_reference(reference_snapshot),
            },
            'teacher',
        )
        active_snapshot = self.map_snapshot(version='v5')
        persisted_reference = server.get_navigation_home(include_reference=True)['reference_map']
        self.assertIsNotNone(persisted_reference)
        unpacked_reference = server._unpack_navigation_home_reference(persisted_reference)
        active_reference = server._pack_navigation_home_reference(active_snapshot)
        self.assertEqual(
            [unpacked_reference['map'][key] == active_reference['map'][key]
             for key in ('map_id', 'frame_id', 'resolution_m', 'width', 'height', 'origin')],
            [True] * 6,
        )
        self.assertEqual(
            persisted_reference['occupancy_zlib_b64'],
            active_reference['occupancy_zlib_b64'],
        )
        with patch.object(server, 'navigation_map_snapshot', return_value=active_snapshot), patch.object(server, 'ensure_sdk_motion_available'), patch.object(
            server, 'active_lidar_scan', return_value=None
        ), patch.object(server, 'robot_status', return_value={'running': False}), patch.object(
            server, '_select_navigation_controller_mode', return_value='legacy'
        ), patch.object(
            server,
            'navigation_start_route',
            return_value={'operation_id': 'home-return-operation', 'status': 'accepted'},
        ) as start_route:
            response = self.client.post('/api/navigation/home/return', headers=self.teacher_headers)

        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(response.json()['operation_id'], 'home-return-operation')
        self.assertEqual(start_route.call_args.args[0:4], (
            'classroom', 'v5', 'map', [{'x': 2.5, 'y': -1.25, 'yaw_rad': 1.1}],
        ))
        self.assertEqual(start_route.call_args.kwargs['planner_mode'], 'live')
        self.assertTrue(start_route.call_args.kwargs['allow_map_version_update'])
        self.assertEqual(response.json()['origin_alignment']['status'], 'same_reference_grid')

    def test_return_home_aligns_changed_map_and_keeps_live_nav(self):
        reference_snapshot = self.map_snapshot()
        server.save_navigation_home(
            {
                'map_id': 'classroom',
                'map_version': 'v4',
                'frame_id': 'map',
                'x': 2.5,
                'y': -1.25,
                'yaw_rad': 1.1,
                'reference_map': server._pack_navigation_home_reference(reference_snapshot),
            },
            'teacher',
        )
        active_snapshot = self.map_snapshot(
            map_id='classroom-rebuilt', version='v1', frame_id='active_map'
        )
        with patch.object(server, 'navigation_map_snapshot', return_value=active_snapshot), patch.object(
            server, 'ensure_sdk_motion_available'
        ), patch.object(server, 'active_lidar_scan', return_value=None), patch.object(
            server, 'robot_status', return_value={'running': False}
        ), patch.object(
            server, '_select_navigation_controller_mode', return_value='legacy'
        ), patch.object(
            server,
            'navigation_start_route',
            return_value={'operation_id': 'aligned-home-return', 'status': 'accepted'},
        ) as start_route:
            response = self.client.post('/api/navigation/home/return', headers=self.teacher_headers)

        self.assertEqual(response.status_code, 200, response.json())
        self.assertEqual(response.json()['origin_alignment']['algorithm'], 'bounded_occupancy_fft_se2_v1')
        self.assertEqual(start_route.call_args.args[0:3], (
            'classroom-rebuilt', 'v1', 'active_map',
        ))
        self.assertEqual(start_route.call_args.kwargs['planner_mode'], 'live')

    def test_ambiguous_origin_alignment_blocks_route_dispatch(self):
        reference_snapshot = self.map_snapshot()
        server.save_navigation_home(
            {
                'map_id': 'classroom',
                'map_version': 'v4',
                'frame_id': 'map',
                'x': 2.5,
                'y': -1.25,
                'yaw_rad': 1.1,
                'reference_map': server._pack_navigation_home_reference(reference_snapshot),
            },
            'teacher',
        )
        active_snapshot = self.map_snapshot(
            map_id='classroom-rebuilt', version='v1', frame_id='active_map'
        )
        with patch.object(server, 'navigation_map_snapshot', return_value=active_snapshot), patch.object(
            server,
            'align_occupancy_maps',
            side_effect=server.MapAlignmentError('Map alignment is ambiguous.'),
        ), patch.object(server, 'navigation_start_route') as start_route:
            response = self.client.post('/api/navigation/home/return', headers=self.teacher_headers)

        self.assertEqual(response.status_code, 409)
        self.assertIn('Map alignment is ambiguous', response.json()['detail'])
        start_route.assert_not_called()

    def test_return_home_blocks_map_identity_or_frame_when_alignment_fails(self):
        reference_snapshot = self.map_snapshot()
        server.save_navigation_home(
            {
                'map_id': 'classroom',
                'map_version': 'v4',
                'frame_id': 'map',
                'x': 2.5,
                'y': -1.25,
                'yaw_rad': 1.1,
                'reference_map': server._pack_navigation_home_reference(reference_snapshot),
            },
            'teacher',
        )
        for map_id, frame_id in (
            ('different-room', 'map'),
            ('classroom', 'odom'),
        ):
            active_snapshot = self.map_snapshot(map_id=map_id, version='v5', frame_id=frame_id)
            with patch.object(server, 'navigation_map_snapshot', return_value=active_snapshot), patch.object(
                server,
                'align_occupancy_maps',
                side_effect=server.MapAlignmentError('No confident map match.'),
            ), patch.object(server, 'navigation_start_route') as start_route:
                response = self.client.post('/api/navigation/home/return', headers=self.teacher_headers)
            self.assertEqual(response.status_code, 409)
            self.assertIn('No confident map match', response.json()['detail'])
            start_route.assert_not_called()

    def test_return_home_requires_reference_for_legacy_saved_origins(self):
        server.save_navigation_home(
            {
                'map_id': 'classroom',
                'map_version': 'v4',
                'frame_id': 'map',
                'x': 2.5,
                'y': -1.25,
                'yaw_rad': 1.1,
            },
            'teacher',
        )
        with patch.object(server, 'navigation_map_snapshot', return_value=self.map_snapshot()), patch.object(
            server, 'navigation_start_route'
        ) as start_route:
            response = self.client.post('/api/navigation/home/return', headers=self.teacher_headers)
        self.assertEqual(response.status_code, 409)
        self.assertIn('Set the origin again', response.json()['detail'])
        start_route.assert_not_called()

    def test_return_home_rejects_origin_footprint_outside_map(self):
        reference_snapshot = self.map_snapshot()
        server.save_navigation_home(
            {
                'map_id': 'classroom',
                'map_version': 'v4',
                'frame_id': 'map',
                'x': -4.9,
                'y': 0.0,
                'yaw_rad': 0.0,
                'reference_map': server._pack_navigation_home_reference(reference_snapshot),
            },
            'teacher',
        )
        with patch.object(server, 'navigation_map_snapshot', return_value=reference_snapshot), patch.object(
            server, 'navigation_start_route'
        ) as start_route:
            response = self.client.post('/api/navigation/home/return', headers=self.teacher_headers)
        self.assertEqual(response.status_code, 409)
        self.assertIn('outside the active map', response.json()['detail'])
        start_route.assert_not_called()

    def test_robot_camera_frame_proxy_is_teacher_only_and_topic_allowlisted(self):
        topic = '/camera/color/image_raw'
        payload = {
            'topic': topic,
            'frame_id': 'camera_color_optical_frame',
            'timestamp': server.datetime.now(server.timezone.utc).isoformat(),
            'receive_age_ms': 4,
            'stamp_age_ms': 8,
            'encoding': 'rgb8',
            'width': 1,
            'height': 1,
            'step': 3,
            'data_base64': 'YWJj',
        }
        provider_response = type('ProviderResponse', (), {
            'status_code': 200,
            'json': lambda self: payload,
        })()
        server._CAMERA_FRAME_LAST_REQUEST.clear()
        with patch.dict(
            os.environ,
            {
                'G1_CAMERA_TOPICS_JSON': json.dumps([
                    {'topic': topic, 'frame_id': 'camera_color_optical_frame'},
                ]),
                'G1_DISTANCE_PROVIDER_URL': 'http://127.0.0.1:8181/distance/front',
                'G1_DISTANCE_PROVIDER_TOKEN': 'provider-token',
            },
        ), patch.object(server.httpx, 'get', return_value=provider_response) as provider_request:
            teacher_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.teacher_headers,
                params={'topic': topic},
            )
            limited_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.teacher_headers,
                params={'topic': topic},
            )
            student_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.student_headers,
                params={'topic': topic},
            )
            unknown_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.teacher_headers,
                params={'topic': '/camera/not-configured'},
            )
            server._CAMERA_FRAME_LAST_REQUEST.clear()
            payload['timestamp'] = '2020-01-01T00:00:00+00:00'
            stale_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.teacher_headers,
                params={'topic': topic},
            )
            server._CAMERA_FRAME_LAST_REQUEST.clear()
            payload.update(
                timestamp=server.datetime.now(server.timezone.utc).isoformat(),
                step=2,
                data_base64='YWI=',
            )
            invalid_stride_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.teacher_headers,
                params={'topic': topic},
            )
            server._CAMERA_FRAME_LAST_REQUEST.clear()
            payload.update(encoding='16uc1', step=2, data_base64='AQI=', big_endian=True)
            depth_response = self.client.get(
                '/api/sensors/camera/frame',
                headers=self.teacher_headers,
                params={'topic': topic},
            )

        self.assertEqual(teacher_response.status_code, 200)
        self.assertEqual(teacher_response.content, b'abc')
        self.assertEqual(teacher_response.headers['X-Camera-Frame-Id'], 'camera_color_optical_frame')
        self.assertEqual(teacher_response.headers['Cache-Control'], 'no-store, no-cache, max-age=0')
        self.assertEqual(student_response.status_code, 403)
        self.assertEqual(unknown_response.status_code, 404)
        self.assertEqual(limited_response.status_code, 429)
        self.assertEqual(stale_response.status_code, 503)
        self.assertEqual(invalid_stride_response.status_code, 502)
        self.assertEqual(depth_response.status_code, 200)
        self.assertEqual(depth_response.content, b'\x01\x02')
        self.assertEqual(depth_response.headers['X-Camera-Big-Endian'], '1')
        self.assertEqual(provider_request.call_count, 4)
        self.assertEqual(provider_request.call_args.kwargs['headers']['Authorization'], 'Bearer provider-token')

    def test_sensor_preview_routes_are_teacher_only_and_bound_pointcloud_data(self):
        point_payload = {
            'source_id': 'mid360-front',
            'frame_id': 'pelvis',
            'timestamp': server.datetime.now(server.timezone.utc).isoformat(),
            'receive_age_ms': 5,
            'stamp_age_ms': 8,
            'points': [[1.0, 0.1, 0.0]],
        }
        telemetry_payload = {
            'imu': {'status': 'available', 'samples': []},
            'odometry': [],
        }
        provider_payload = point_payload
        provider_response = type('ProviderResponse', (), {
            'status_code': 200,
            'json': lambda self: provider_payload,
        })()
        server._CAMERA_FRAME_LAST_REQUEST.clear()
        with patch.dict(
            os.environ,
            {
                'G1_DISTANCE_PROVIDER_URL': 'http://127.0.0.1:8181/distance/front',
                'G1_DISTANCE_PROVIDER_TOKEN': 'provider-token',
            },
        ), patch.object(server.httpx, 'get', return_value=provider_response) as provider_request:
            point_response = self.client.get(
                '/api/sensors/lidar/preview',
                headers=self.teacher_headers,
                params={'source_id': 'mid360-front'},
            )
            point_limited = self.client.get(
                '/api/sensors/lidar/preview',
                headers=self.teacher_headers,
                params={'source_id': 'mid360-front'},
            )
            point_student = self.client.get(
                '/api/sensors/lidar/preview',
                headers=self.student_headers,
                params={'source_id': 'mid360-front'},
            )
            self.assertEqual(point_response.status_code, 200)
            self.assertEqual(point_response.json()['points'], point_payload['points'])
            self.assertEqual(point_response.headers['Cache-Control'], 'no-store, no-cache, max-age=0')
            self.assertEqual(point_limited.status_code, 429)
            self.assertEqual(point_student.status_code, 403)
            self.assertTrue(provider_request.call_args.args[0].endswith('/lidar/preview'))

            server._CAMERA_FRAME_LAST_REQUEST.clear()
            provider_payload = {**point_payload, 'points': [[float('nan'), 0.0, 0.0]]}
            invalid_point = self.client.get(
                '/api/sensors/lidar/preview',
                headers=self.teacher_headers,
                params={'source_id': 'mid360-front'},
            )
            self.assertEqual(invalid_point.status_code, 502)

            server._CAMERA_FRAME_LAST_REQUEST.clear()
            provider_payload = telemetry_payload
            telemetry_response = self.client.get(
                '/api/sensors/telemetry',
                headers=self.teacher_headers,
            )
            self.assertEqual(telemetry_response.status_code, 200)
            self.assertEqual(telemetry_response.json(), telemetry_payload)
            self.assertTrue(provider_request.call_args.args[0].endswith('/telemetry'))


class LegacyArmWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patcher = patch.object(
            server, "DB_PATH", os.path.join(self.temp_dir.name, "arm-workspaces.db")
        )
        self.db_patcher.start()
        server.init_db()

    def tearDown(self):
        self.db_patcher.stop()
        self.temp_dir.cleanup()

    def test_arm_test_reports_the_low_state_unavailable_reason(self):
        request = server.LegacyArmTargetTestRequest(
            target_rad=[0.2, 0.3, 0.1, 0.9, 0.2, 0.2, -0.3, 0.1, 0.9, -0.2],
            confirm_robot_stationary=True,
            confirm_arm_area_clear=True,
        )
        with patch.object(server, "_ARM_TEST_LOW_STATE_WAIT_SECONDS", 0), patch.object(
            server, "ensure_sdk_motion_available"
        ), patch.object(
            server,
            "robot_low_state",
            return_value={
                "status": "unavailable",
                "reason": "Unitree rt/lowstate subscription is unavailable.",
            },
        ), patch.object(server, "get_robot_pose") as get_pose:
            with self.assertRaises(HTTPException) as raised:
                server.run_legacy_arm_target_test(request, {"role": "teacher", "username": "teacher"})
        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("Unitree rt/lowstate subscription is unavailable", raised.exception.detail)
        get_pose.assert_not_called()

    def workspace(self):
        evidence_id = f"armtest_{uuid.uuid4().hex}"
        workspace = {
            "schema_version": 1,
            "id": "arm-motion-test",
            "name": "Test motion",
            "keyframes": [{
                "id": "keyframe-1",
                "target_rad": [0.35, 0.18, 0, 0.87, 0, 0.35, -0.18, 0, 0.87, 0],
                "transition_seconds": 0,
                "hold_seconds": 1,
            }],
            "preview_sample_hz": 15,
            "ending": {"behavior": "release_in_final"},
            "lifecycle": {
                "test_status": "passed",
                "test_evidence": {
                    "evidence_id": evidence_id,
                    "passed_threshold": True,
                    "sample_count": 10,
                },
                "approved": True,
                "published_command": None,
                "teacher_review": {
                    "observed": True,
                    "reviewed_at": "2025-01-01T00:00:00Z",
                    "reviewed_by": "teacher",
                    "notes": "Observed the complete motion.",
                },
            },
            "editor": {"selected_keyframe_id": "keyframe-1", "playback_time_seconds": 0},
        }
        conn = server.get_db_connection()
        try:
            conn.execute(
                """
                INSERT INTO legacy_arm_test_evidence
                    (evidence_id, workspace_id, username, evidence_json)
                VALUES (?, ?, ?, ?)
                """,
                (evidence_id, workspace["id"], "teacher", json.dumps({
                    "evidence_id": evidence_id,
                    "workspace_id": workspace["id"],
                    "passed_threshold": True,
                })),
            )
            conn.commit()
        finally:
            conn.close()
        return workspace

    def test_workspace_storage_preserves_editor_stage_until_the_path_changes(self):
        workspace = self.workspace()
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        workspace["editor"]["playback_time_seconds"] = 0.5
        server._store_arm_workspace(workspace, "teacher")
        saved = server.list_legacy_arm_workspaces({"role": "teacher", "username": "teacher"})["workspaces"][0]
        self.assertEqual(saved["editor"]["playback_time_seconds"], 0.5)
        self.assertTrue(saved["lifecycle"]["approved"])

        workspace["keyframes"][0]["target_rad"][0] = 0.5
        workspace["keyframes"][0]["transition_seconds"] = 0.3
        workspace["return_transition_seconds"] = max(
            server.CONTROL_PERIOD_SECONDS,
            max(
                abs(value - default)
                for value, default in zip(
                    workspace["keyframes"][0]["target_rad"],
                    server.DEFAULT_ARM_POSE_RAD,
                )
            ) / server.DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        )
        changed = server._store_arm_workspace(workspace, "teacher")
        self.assertEqual(changed["lifecycle"]["test_status"], "untested")
        self.assertFalse(changed["lifecycle"]["approved"])

    def test_deleting_arm_workspace_removes_its_publication_and_test_evidence(self):
        workspace = self.workspace()
        published_id = f"sm_{uuid.uuid4().hex}"
        workspace["lifecycle"]["published_command"] = published_id
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        server.create_shared_starter_motion(
            "Published arm action",
            f"robot.arm_motion({json.dumps(workspace['id'])})",
            "legacy",
            "teacher",
        )
        conn = server.get_db_connection()
        try:
            row = conn.execute(
                "SELECT motion_id FROM starter_motions WHERE code = ?",
                (f"robot.arm_motion({json.dumps(workspace['id'])})",),
            ).fetchone()
            self.assertIsNotNone(row)
            published_id = row["motion_id"]
            workspace["lifecycle"]["published_command"] = published_id
            server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        finally:
            conn.close()

        result = server.delete_legacy_arm_workspace(
            workspace["id"],
            {"role": "teacher", "username": "teacher"},
        )
        self.assertEqual(result["status"], "deleted")
        self.assertEqual(result["id"], workspace["id"])
        self.assertEqual(result["published_motion_id"], published_id)
        conn = server.get_db_connection()
        try:
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM legacy_arm_workspaces WHERE username = ? AND workspace_id = ?",
                ("teacher", workspace["id"]),
            ).fetchone())
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM starter_motions WHERE motion_id = ?",
                (published_id,),
            ).fetchone())
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM legacy_arm_test_evidence WHERE username = ? AND workspace_id = ?",
                ("teacher", workspace["id"]),
            ).fetchone())
        finally:
            conn.close()

    def test_arm_workspace_deletion_is_teacher_only_and_user_scoped(self):
        with self.assertRaises(HTTPException) as raised:
            server.delete_legacy_arm_workspace(
                "arm-motion-test",
                {"role": "student", "username": "student"},
            )
        self.assertEqual(raised.exception.status_code, 403)

        with self.assertRaises(HTTPException) as raised:
            server.delete_legacy_arm_workspace(
                "missing-arm-motion",
                {"role": "teacher", "username": "teacher"},
            )
        self.assertEqual(raised.exception.status_code, 404)

    def test_teacher_arm_demo_runs_without_persisting_a_workspace(self):
        workspace = self.workspace()
        workspace["keyframes"][0]["transition_seconds"] = server.CONTROL_PERIOD_SECONDS
        request = server.TeacherArmDemoRequest(
            workspace=workspace,
            confirm_robot_stationary=True,
            confirm_arm_area_clear=True,
        )
        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "robot_status", return_value={"sdkAvailable": True, "running": False}
        ), patch.object(server, "clear_robot_stop_request"), patch.object(
            server,
            "execute_teacher_arm_demo",
            return_value={"status": "completed", "arm_control_released": True},
        ) as execute_demo, patch.object(server, "stop_low_state_subscriber"):
            result = server.run_teacher_arm_demo(request, {"role": "teacher", "username": "teacher"})

        self.assertEqual(result["status"], "completed")
        self.assertIn("nothing was saved", result["message"])
        execute_demo.assert_called_once()
        self.assertEqual(
            server.list_legacy_arm_workspaces({"role": "teacher", "username": "teacher"})["workspaces"],
            [],
        )

    def test_workspace_migrates_legacy_return_duration_to_final_pose_hold(self):
        workspace = self.workspace()
        workspace["keyframes"][0]["hold_seconds"] = 0.5
        workspace["ending"] = {"behavior": "return_to_start", "return_seconds": 2.0}
        saved = server._store_arm_workspace(workspace, "teacher")
        self.assertEqual(saved["ending"], {"behavior": "release_in_final"})
        self.assertEqual(saved["keyframes"][0]["hold_seconds"], 2.0)

    def test_workspace_validation_rejects_joint_limits_and_unsafe_timing(self):
        workspace = self.workspace()
        workspace["keyframes"][0]["target_rad"][0] = 4
        with self.assertRaises(HTTPException) as raised:
            server._validate_arm_workspace(workspace)
        self.assertEqual(raised.exception.status_code, 400)

        workspace = self.workspace()
        workspace["keyframes"][0]["target_rad"][0] = 0.85
        with self.assertRaises(HTTPException) as raised:
            server._validate_arm_workspace(workspace)
        self.assertIn("too short", raised.exception.detail)

    def test_workspace_validates_waist_yaw_limits_and_transition_timing(self):
        workspace = self.workspace()
        workspace["keyframes"][0]["waist_yaw_rad"] = 0.6
        workspace["keyframes"][0]["transition_seconds"] = 0.04
        server._validate_arm_workspace(workspace)

        workspace["keyframes"][0]["transition_seconds"] = 0.01
        with self.assertRaisesRegex(HTTPException, "too short"):
            server._validate_arm_workspace(workspace)

        workspace["keyframes"][0]["transition_seconds"] = 0.04
        workspace["keyframes"][0]["waist_yaw_rad"] = 3.0
        with self.assertRaisesRegex(HTTPException, "Waist yaw"):
            server._validate_arm_workspace(workspace)

    def test_recorded_return_samples_are_validated_and_invalidate_approval(self):
        workspace = self.workspace()
        release_target = list(server.DEFAULT_ARM_POSE_RAD)
        release_target[0] = 0.45
        workspace["return_samples"] = [{
            "id": "release-1",
            "target_rad": release_target,
            "transition_seconds": 0.1,
        }]
        workspace["return_transition_seconds"] = 0.1
        server._validate_arm_workspace(workspace)

        workspace["return_samples"][0]["transition_seconds"] = 0.001
        with self.assertRaisesRegex(HTTPException, "recorded return sample 1 is too short"):
            server._validate_arm_workspace(workspace)

        workspace["motion_type"] = "gesture"
        workspace["keyframes"].append({
            "id": "keyframe-2",
            "target_rad": list(server.DEFAULT_ARM_POSE_RAD),
            "transition_seconds": 0,
            "hold_seconds": 0,
        })
        workspace["return_samples"] = [{
            "id": f"release-{index}",
            "target_rad": release_target,
            "transition_seconds": 0.1,
        } for index in range(128)]
        with self.assertRaisesRegex(HTTPException, "130-target physical test limit"):
            server._validate_arm_workspace(workspace)

        workspace["return_samples"] = [{
            "id": "release-1",
            "target_rad": release_target,
            "transition_seconds": 0.1,
        }]
        workspace["return_samples"][0]["transition_seconds"] = 0.1
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        workspace["return_samples"][0]["target_rad"][0] = 0.5
        changed = server._store_arm_workspace(workspace, "teacher")
        self.assertEqual(changed["lifecycle"]["test_status"], "untested")
        self.assertFalse(changed["lifecycle"]["approved"])

    def test_arm_physical_test_requires_recorded_return_samples_in_order(self):
        workspace = self.workspace()
        release_target = list(server.DEFAULT_ARM_POSE_RAD)
        release_target[0] = 0.45
        workspace["return_samples"] = [{
            "id": "release-1",
            "target_rad": release_target,
            "transition_seconds": 0.1,
        }]
        workspace["return_transition_seconds"] = 0.1
        request = server.LegacyArmTargetTestRequest(
            targets_rad=[workspace["keyframes"][0]["target_rad"], list(server.DEFAULT_ARM_POSE_RAD)],
            transition_seconds=[0, 0.1],
            hold_seconds_by_target=[1, 0],
            candidate_id=workspace["id"],
            workspace=workspace,
            confirm_robot_stationary=True,
            confirm_arm_area_clear=True,
        )
        with patch.object(server, "ensure_sdk_motion_available"):
            with self.assertRaisesRegex(HTTPException, "does not match the saved trajectory"):
                server.run_legacy_arm_target_test(
                    request,
                    {"role": "teacher", "username": "teacher"},
                )

    def test_workspace_validation_rejects_body_intersection_and_colliding_transition(self):
        workspace = self.workspace()
        workspace["keyframes"][0]["target_rad"] = [
            -1.36, -1.21, -0.25, 0.96, -1.42,
            0.35, -0.18, 0, 0.87, 0,
        ]
        with self.assertRaisesRegex(HTTPException, "self-collision"):
            server._validate_arm_workspace(workspace)

        from_target = [
            -2.6387624205835163, -0.16749841105891394, -2.567105369204655, -0.2859221752244049, 0.6076342563331125,
            0.6918672302784401, -0.5308308464521543, -1.0842750067776068, -0.8441541478503496, -0.011344014201313257,
        ]
        to_target = [
            1.503431018451229, -0.26484359332593166, 0.5955426988005637, -0.636460356770549, -0.1646409305557608,
            -1.4100507802190259, 0.39235709491185844, -0.21459447645116603, -0.961234364756383, 0.2916788547672331,
        ]
        workspace = self.workspace()
        workspace["motion_type"] = "gesture"
        workspace["keyframes"] = [
            {"id": "keyframe-1", "target_rad": from_target, "transition_seconds": 1, "hold_seconds": 0},
            {"id": "keyframe-2", "target_rad": to_target, "transition_seconds": 1, "hold_seconds": 0},
        ]
        workspace["return_transition_seconds"] = 1
        with self.assertRaisesRegex(HTTPException, "transition passes through"):
            server._validate_arm_workspace(workspace)

    def test_workspace_type_and_relaxed_return_require_matching_safe_targets(self):
        workspace = self.workspace()
        workspace["motion_type"] = "gesture"
        with self.assertRaisesRegex(HTTPException, "at least two"):
            server._validate_arm_workspace(workspace)

        workspace = self.workspace()
        workspace["motion_type"] = "pose"
        workspace["keyframes"].append({
            **workspace["keyframes"][0],
            "id": "keyframe-2",
        })
        with self.assertRaisesRegex(HTTPException, "exactly one"):
            server._validate_arm_workspace(workspace)

        workspace = self.workspace()
        workspace["keyframes"][0]["target_rad"][0] += 0.5
        workspace["keyframes"][0]["transition_seconds"] = 1
        workspace["return_transition_seconds"] = server.CONTROL_PERIOD_SECONDS
        with self.assertRaisesRegex(HTTPException, "return transition is too short"):
            server._validate_arm_workspace(workspace)

    def test_workspace_validation_accepts_more_than_32_keyframes(self):
        workspace = self.workspace()
        template = workspace["keyframes"][0]
        workspace["keyframes"] = [
            {**template, "id": f"keyframe-{index}"}
            for index in range(1, 34)
        ]
        server._validate_arm_workspace(workspace)

    def test_schema_two_stores_transition_separately_and_invalidates_changed_timing(self):
        workspace = self.workspace()
        keyframe = workspace["keyframes"][0]
        keyframe["target_rad"][0] = 0.5
        keyframe.pop("transition_seconds")
        workspace["schema_version"] = 2
        workspace["transitions"] = [{
            "id": "transition-1",
            "from_keyframe_id": None,
            "to_keyframe_id": keyframe["id"],
            "duration_seconds": 0.3,
        }]
        server._validate_arm_workspace(workspace)
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)

        workspace["transitions"][0]["duration_seconds"] = 0.4
        changed = server._store_arm_workspace(workspace, "teacher")
        self.assertEqual(changed["lifecycle"]["test_status"], "untested")
        self.assertFalse(changed["lifecycle"]["approved"])

        workspace["transitions"][0]["from_keyframe_id"] = "missing-pose"
        with self.assertRaises(HTTPException) as raised:
            server._validate_arm_workspace(workspace)
        self.assertIn("connect", raised.exception.detail)

    def test_naturalization_preserves_keyframes_and_validates_native_segments(self):
        workspace = self.workspace()
        frame = workspace["keyframes"][0]
        frame.pop("transition_seconds")
        workspace["schema_version"] = 2
        workspace["transitions"] = [{
            "id": "transition-1",
            "from_keyframe_id": None,
            "to_keyframe_id": frame["id"],
            "duration_seconds": server.CONTROL_PERIOD_SECONDS,
        }]
        workspace["return_transition_seconds"] = server.CONTROL_PERIOD_SECONDS
        expected_target = list(frame["target_rad"])

        def fake_generate(start, target, *, minimum_duration_seconds, **_):
            return {
                "duration_seconds": minimum_duration_seconds,
                "time_seconds": [0.0, minimum_duration_seconds],
                "positions_rad": [list(start), list(target)],
                "peak_velocity_rad_s": [0.0] * len(start),
                "peak_acceleration_rad_s2": [0.0] * len(start),
                "peak_jerk_rad_s3": [0.0] * len(start),
            }

        with patch.object(server, "generate_arm_trajectory", side_effect=fake_generate):
            result = server.naturalize_legacy_arm_workspace(
                {"workspace": workspace},
                {"role": "teacher", "username": "teacher"},
            )

        naturalized = result["workspace"]
        self.assertEqual(naturalized["trajectory_profile"], "ruckig")
        self.assertEqual(naturalized["keyframes"][0]["target_rad"], expected_target)
        self.assertEqual(len(naturalized["naturalization"]["segments"]), 2)
        self.assertEqual(result["timing_adjustments"], [])
        server._validate_arm_workspace(naturalized)

    def test_explicit_approval_requires_passing_physical_evidence(self):
        workspace = self.workspace()
        workspace["lifecycle"]["test_status"] = "untested"
        workspace["lifecycle"]["approved"] = False
        server._store_arm_workspace(workspace, "teacher")
        with self.assertRaises(HTTPException) as raised:
            server.approve_legacy_arm_workspace(
                workspace["id"],
                server.ArmMotionApprovalRequest(
                    teacher_observation_confirmed=True,
                    observation_notes="Observed.",
                ),
                {"role": "teacher", "username": "teacher"},
            )
        self.assertEqual(raised.exception.status_code, 409)

    def test_physical_test_persists_raw_evidence_and_teacher_observation(self):
        workspace = self.workspace()
        keyframe = workspace["keyframes"][0]
        keyframe.pop("transition_seconds")
        workspace["schema_version"] = 2
        workspace["transitions"] = [{
            "id": "transition-1",
            "from_keyframe_id": None,
            "to_keyframe_id": keyframe["id"],
            "duration_seconds": server.CONTROL_PERIOD_SECONDS,
        }]
        workspace["return_transition_seconds"] = server.CONTROL_PERIOD_SECONDS

        def fake_generate(start, target, *, minimum_duration_seconds, **_):
            return {
                "duration_seconds": minimum_duration_seconds,
                "time_seconds": [0.0, minimum_duration_seconds],
                "positions_rad": [list(start), list(target)],
                "peak_velocity_rad_s": [0.0] * len(start),
                "peak_acceleration_rad_s2": [0.0] * len(start),
                "peak_jerk_rad_s3": [0.0] * len(start),
            }

        with patch.object(server, "generate_arm_trajectory", side_effect=fake_generate):
            workspace = server.naturalize_legacy_arm_workspace(
                {
                    "workspace": workspace,
                    "max_velocity_rad_s": 1.25,
                    "max_acceleration_rad_s2": 2.5,
                    "max_jerk_rad_s3": 9.0,
                },
                {"role": "teacher", "username": "teacher"},
            )["workspace"]
        workspace["lifecycle"] = {
            "test_status": "untested",
            "test_evidence": None,
            "approved": False,
            "published_command": None,
        }
        server._store_arm_workspace(workspace, "teacher")
        keyframe = workspace["keyframes"][0]
        return_duration = workspace["return_transition_seconds"]
        request = server.LegacyArmTargetTestRequest(
            targets_rad=[keyframe["target_rad"], list(server.DEFAULT_ARM_POSE_RAD)],
            candidate_id=workspace["id"],
            transition_seconds=[
                workspace["transitions"][0]["duration_seconds"],
                return_duration,
            ],
            hold_seconds_by_target=[keyframe["hold_seconds"], 0],
            workspace=workspace,
            confirm_robot_stationary=True,
            confirm_arm_area_clear=True,
        )
        report = {
            "status": "completed",
            "candidate_id": workspace["id"],
            "catalog_id": None,
            "tested_at": "2025-01-01T00:00:00Z",
            "sample_count": 10,
            "target_results": [{"sample_count": 10}],
            "p95_error_rad_by_joint": {"left_elbow_joint": 0.01},
            "threshold_rad": 0.1,
            "passed_threshold": True,
            "telemetry_quality": {"distinct_low_state_samples": 10},
            "recording": {
                "frames": [{"time": 0.5, "joints": [0.0] * 23, "low_state": {"motor_count": 35}}],
                "calibration_readings": [{"target_index": 0, "readings": {"pose": {"frame_id": "odom"}}}],
            },
        }
        capture_order = []
        low_state_attempts = {"count": 0}

        def capture_low_state():
            capture_order.append("low_state")
            low_state_attempts["count"] += 1
            if low_state_attempts["count"] == 1:
                return {
                    "status": "unavailable",
                    "reason": "Waiting for the first Unitree rt/lowstate message.",
                }
            return {
                "status": "available",
                "received_at": "2025-01-01T00:00:00Z",
                "age_ms": 10.0,
                "motor_state": [{"q": 0.0} for _ in range(35)],
                "motor_joint_mapping": [
                    {"joint_name": name, "motor_index": index}
                    for name, index in server.JOINT_MOTOR_INDICES
                ],
            }

        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "test_legacy_arm_targets", return_value=report
        ) as test_target, patch.object(
            server,
            "get_robot_pose",
            side_effect=lambda *args: (
                capture_order.append("pose"),
                {
                    "ready": True,
                    "preferred_frame": "odom",
                    "poses": [{
                        "ready": True,
                        "frame_id": "odom",
                        "base_frame": "base_link",
                        "x": 0.0,
                        "y": 0.0,
                        "z": 0.8,
                        "yaw_rad": 0.0,
                        "timestamp": "2025-01-01T00:00:00Z",
                        "age_ms": 10.0,
                        "source": "tf2",
                    }],
                },
            )[1],
        ), patch.object(
            server,
            "robot_low_state",
            side_effect=capture_low_state,
        ), patch.object(server.time, "sleep"):
            result = server.run_legacy_arm_target_test(request, {"role": "teacher", "username": "teacher"})

        test_target.assert_called_once()
        self.assertEqual(capture_order, ["low_state", "low_state", "pose"])
        self.assertTrue(test_target.call_args.kwargs["include_recording"])
        self.assertEqual(test_target.call_args.kwargs["trajectory_profile"], "ruckig")
        self.assertEqual(
            {
                key: test_target.call_args.kwargs[key]
                for key in (
                    "max_velocity_rad_s",
                    "max_acceleration_rad_s2",
                    "max_jerk_rad_s3",
                )
            },
            {
                "max_velocity_rad_s": 1.25,
                "max_acceleration_rad_s2": 2.5,
                "max_jerk_rad_s3": 9.0,
            },
        )
        self.assertEqual(result["workspace"]["lifecycle"]["test_status"], "passed")
        self.assertNotIn("recording", result)
        evidence_id = result["evidence_id"]
        self.assertEqual(result["workspace"]["lifecycle"]["test_evidence"]["evidence_id"], evidence_id)
        evidence = server.get_legacy_arm_workspace_evidence(
            workspace["id"], {"role": "teacher", "username": "teacher"}
        )
        self.assertEqual(evidence["recording"]["frames"][0]["low_state"]["motor_count"], 35)
        with self.assertRaises(HTTPException) as raised:
            server.get_legacy_arm_workspace_evidence(
                workspace["id"], {"role": "student", "username": "student"}
            )
        self.assertEqual(raised.exception.status_code, 403)

        approved = server.approve_legacy_arm_workspace(
            workspace["id"],
            server.ArmMotionApprovalRequest(
                teacher_observation_confirmed=True,
                observation_notes="Observed the whole motion.",
            ),
            {"role": "teacher", "username": "teacher"},
        )
        self.assertTrue(approved["lifecycle"]["approved"])
        reviewed_evidence = server.get_legacy_arm_workspace_evidence(
            workspace["id"], {"role": "teacher", "username": "teacher"}
        )
        self.assertEqual(
            reviewed_evidence["teacher_review"]["notes"],
            "Observed the whole motion.",
        )

    def test_gesture_test_returns_to_rest_without_an_unrequested_repeat(self):
        workspace = self.workspace()
        workspace["motion_type"] = "gesture"
        first_frame = workspace["keyframes"][0]
        second_target = list(first_frame["target_rad"])
        second_target[0] += 0.3
        workspace["keyframes"].append({
            "id": "keyframe-2",
            "target_rad": second_target,
            "transition_seconds": 0.1,
            "hold_seconds": 0,
        })
        server._normalize_arm_workspace_type(workspace)
        server._validate_arm_workspace(workspace)
        request = server.LegacyArmTargetTestRequest(
            targets_rad=[
                first_frame["target_rad"],
                second_target,
                first_frame["target_rad"],
                list(server.DEFAULT_ARM_POSE_RAD),
            ],
            transition_seconds=[
                first_frame["transition_seconds"],
                0.1,
                workspace["return_transition_seconds"],
                workspace["return_transition_seconds"],
            ],
            hold_seconds_by_target=[first_frame["hold_seconds"], 0, 0, 0],
            candidate_id=workspace["id"],
            workspace=workspace,
            confirm_robot_stationary=True,
            confirm_arm_area_clear=True,
        )
        with patch.object(server, "ensure_sdk_motion_available"):
            with self.assertRaises(HTTPException) as raised:
                server.run_legacy_arm_target_test(
                    request,
                    {"role": "teacher", "username": "teacher"},
                )
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIn("does not match the saved trajectory", raised.exception.detail)

    def test_teacher_can_explicitly_accept_sensor_differences_and_publish(self):
        workspace = self.workspace()
        lifecycle = workspace["lifecycle"]
        evidence_id = lifecycle["test_evidence"]["evidence_id"]
        lifecycle["test_status"] = "failed"
        lifecycle["test_evidence"]["passed_threshold"] = False
        lifecycle["approved"] = False
        lifecycle.pop("teacher_review", None)
        conn = server.get_db_connection()
        try:
            conn.execute(
                "UPDATE legacy_arm_test_evidence SET evidence_json = ? WHERE evidence_id = ?",
                (json.dumps({
                    "evidence_id": evidence_id,
                    "workspace_id": workspace["id"],
                    "passed_threshold": False,
                }), evidence_id),
            )
            conn.commit()
        finally:
            conn.close()
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)

        with self.assertRaises(HTTPException) as raised:
            server.approve_legacy_arm_workspace(
                workspace["id"],
                server.ArmMotionApprovalRequest(teacher_observation_confirmed=True),
                {"role": "teacher", "username": "teacher"},
            )
        self.assertEqual(raised.exception.status_code, 409)

        approved = server.approve_legacy_arm_workspace(
            workspace["id"],
            server.ArmMotionApprovalRequest(
                teacher_observation_confirmed=True,
                accept_sensor_accuracy_differences=True,
                observation_notes="Observed and accepted the sensor variance.",
            ),
            {"role": "teacher", "username": "teacher"},
        )
        self.assertTrue(approved["lifecycle"]["approved"])
        self.assertTrue(
            approved["lifecycle"]["teacher_review"]["accepted_sensor_accuracy_differences"]
        )
        published = server.publish_legacy_arm_workspace(
            workspace["id"],
            {"role": "teacher", "username": "teacher"},
        )
        self.assertTrue(published["workspace"]["lifecycle"]["published_command"])
        self.assertEqual(server.get_published_arm_workspace(workspace["id"])["id"], workspace["id"])

    def test_unsigned_import_cannot_restore_approval_and_signed_export_can(self):
        workspace = self.workspace()
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        exported = server.export_legacy_arm_workspaces(
            server.ArmWorkspaceExportRequest(workspace_ids=[workspace["id"]]),
            {"role": "teacher", "username": "teacher"},
        )
        unsigned_workspace = json.loads(json.dumps(exported["workspaces"][0]))
        unsigned_workspace["id"] = "untrusted-arm-import"
        unsigned_workspace["name"] = "Untrusted import"
        imported = server.import_legacy_arm_workspaces(
            server.ArmWorkspaceImportRequest(workspaces=[unsigned_workspace]),
            {"role": "teacher", "username": "teacher"},
        )
        self.assertFalse(imported["workspaces"][0]["lifecycle"]["approved"])
        self.assertEqual(imported["workspaces"][0]["lifecycle"]["test_status"], "untested")

        trusted = server.import_legacy_arm_workspaces(
            server.ArmWorkspaceImportRequest(
                workspaces=exported["workspaces"],
                export_token=exported["export_token"],
            ),
            {"role": "teacher", "username": "teacher"},
        )
        self.assertTrue(trusted["workspaces"][0]["lifecycle"]["approved"])

    def test_published_shared_motion_resolves_only_while_workspace_is_approved(self):
        workspace = self.workspace()
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        published = server.publish_legacy_arm_workspace(
            workspace["id"], {"role": "teacher", "username": "teacher"}
        )
        self.assertEqual(published["motion"]["controller_version"], "legacy")
        self.assertEqual(
            published["motion"]["code"],
            f'robot.arm_motion("{workspace["id"]}")',
        )
        self.assertEqual(
            published["motion"]["arm_workspace"]["keyframes"],
            workspace["keyframes"],
        )
        shared = server.classroom_codes({"role": "student", "username": "student"})["shared_motions"]
        listed = next(motion for motion in shared if motion["id"] == published["motion"]["id"])
        self.assertEqual(listed["arm_workspace"]["id"], workspace["id"])
        republished = server.publish_legacy_arm_workspace(
            workspace["id"], {"role": "teacher", "username": "teacher"}
        )
        self.assertEqual(republished["motion"]["id"], published["motion"]["id"])
        resolved = server.get_published_arm_workspace(workspace["id"])
        self.assertEqual(resolved["id"], workspace["id"])

        updated = dict(published["workspace"])
        updated["keyframes"] = [dict(updated["keyframes"][0])]
        updated["keyframes"][0]["target_rad"] = list(updated["keyframes"][0]["target_rad"])
        updated["keyframes"][0]["target_rad"][0] = 0.5
        updated["keyframes"][0]["transition_seconds"] = 0.3
        updated["return_transition_seconds"] = max(
            server.CONTROL_PERIOD_SECONDS,
            max(
                abs(value - default)
                for value, default in zip(
                    updated["keyframes"][0]["target_rad"],
                    server.DEFAULT_ARM_POSE_RAD,
                )
            ) / server.DEFAULT_JOINT_SPEED_RAD_PER_SECOND,
        )
        server._store_arm_workspace(updated, "teacher")
        with self.assertRaises(HTTPException) as raised:
            server.get_published_arm_workspace(workspace["id"])
        self.assertEqual(raised.exception.status_code, 409)

    def test_workspace_ids_cannot_collide_across_teachers(self):
        workspace = self.workspace()
        server._store_arm_workspace(workspace, "teacher", allow_stage_restore=True)
        duplicate = self.workspace()
        duplicate["id"] = workspace["id"]
        duplicate["name"] = "Another teacher workspace"
        with self.assertRaises(HTTPException) as raised:
            server._store_arm_workspace(duplicate, "another-teacher", allow_stage_restore=True)
        self.assertEqual(raised.exception.status_code, 409)


if __name__ == '__main__':
    unittest.main()
