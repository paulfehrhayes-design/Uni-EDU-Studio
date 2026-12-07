import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

try:
    from . import server
except ImportError:
    import server


class MotionRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(server, "DB_PATH", os.path.join(self.temp_dir.name, "classroom.db"))
        self.db_patch.start()
        server.init_db()
        self.client = TestClient(server.app)
        self.teacher = self._login("teacher", "teacher")
        self.student = self._login("student1", "student1")

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def _login(self, username, password):
        response = self.client.post(
            "/api/classroom/login",
            json={"username": username, "password": password},
        )
        self.assertEqual(response.status_code, 200)
        return {"Authorization": f"Bearer {response.json()['token']}"}

    def test_removed_controller_routes_and_queue_versions_are_not_registered(self):
        routes = {route.path for route in server.app.routes}
        self.assertFalse(any(path.startswith("/api/duet/") for path in routes))
        rejected = self.client.post(
            "/api/classroom/submit-code",
            headers=self.student,
            json={
                "name": "removed controller",
                "code": "duet.walk(1)",
                "controller_version": "duet",
            },
        )
        self.assertEqual(rejected.status_code, 422)





    def test_safe_mode_setting_is_teacher_only_and_persists_per_teacher(self):
        default = self.client.get("/api/classroom/safe-mode", headers=self.teacher)
        student = self.client.get("/api/classroom/safe-mode", headers=self.student)
        self.assertEqual(default.status_code, 200)
        self.assertFalse(default.json()["enabled"])
        self.assertEqual(default.json()["coverage"], "front_rear_footprint")
        self.assertFalse(default.json()["full_coverage_available"])
        self.assertEqual(student.status_code, 403)

        updated = self.client.put(
            "/api/classroom/safe-mode",
            headers=self.teacher,
            json={"enabled": True},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertTrue(updated.json()["enabled"])
        self.assertTrue(
            self.client.get("/api/classroom/safe-mode", headers=self.teacher).json()["enabled"]
        )

        forbidden = self.client.put(
            "/api/classroom/safe-mode",
            headers=self.student,
            json={"enabled": False},
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_safe_mode_setting_is_passed_to_legacy_physical_runs(self):
        updated = self.client.put(
            "/api/classroom/safe-mode",
            headers=self.teacher,
            json={"enabled": True},
        )
        self.assertEqual(updated.status_code, 200)

        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "execute_robot_program", return_value={"status": "completed"}
        ) as execute_sdk, patch.object(
            server, "active_navigation_operation", return_value=None
        ), patch.object(
            server, "active_lidar_scan", return_value=None
        ), patch.object(server, "robot_status", return_value={"running": False}):
            legacy = self.client.post(
                "/api/run",
                headers=self.teacher,
                json={"code": "robot.walk(1)"},
            )

        self.assertEqual(legacy.status_code, 200)
        execute_sdk.assert_called_once_with(
            "robot.walk(1)",
            arm_motion_provider=server.get_published_arm_workspace,
            safe_mode=True,
            safe_mode_stop_margin_m=server.SAFE_MODE_STOP_MARGIN_METERS,
            prepare_locomotion=False,
            include_command_events=False,
        )



    def test_legacy_joint_state_proxy_is_teacher_only_fresh_and_no_store(self):
        positions = [index / 100 for index in range(23)]
        payload = {
            "joint_names": list(server.G1_JOINT_NAMES),
            "positions_rad": positions,
            "received_at": "2026-03-01T10:00:00+00:00",
            "age_ms": 40,
        }
        provider_response = unittest.mock.Mock(status_code=200)
        provider_response.json.return_value = payload
        with patch.dict(os.environ, {
            "G1_DISTANCE_PROVIDER_URL": "http://127.0.0.1:8181/distance/front",
            "G1_DISTANCE_PROVIDER_TOKEN": "provider-secret",
        }), patch.object(server.httpx, "get", return_value=provider_response) as provider_get:
            response = self.client.get("/api/robot/joint-state", headers=self.teacher)
            forbidden = self.client.get("/api/robot/joint-state", headers=self.student)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["joint_names"], list(server.G1_JOINT_NAMES))
        self.assertEqual(response.json()["positions_rad"], positions)
        self.assertEqual(response.headers["cache-control"], "no-store, no-cache, max-age=0")
        self.assertEqual(forbidden.status_code, 403)
        provider_get.assert_called_once_with(
            "http://127.0.0.1:8181/joint_state",
            headers={"Authorization": "Bearer provider-secret", "Accept": "application/json"},
            timeout=0.5,
            follow_redirects=False,
        )

        stale_response = unittest.mock.Mock(status_code=200)
        stale_response.json.return_value = {**payload, "age_ms": 250.1}
        with patch.dict(os.environ, {
            "G1_DISTANCE_PROVIDER_URL": "http://127.0.0.1:8181/distance/front",
            "G1_DISTANCE_PROVIDER_TOKEN": "provider-secret",
        }), patch.object(server.httpx, "get", return_value=stale_response):
            stale = self.client.get("/api/robot/joint-state", headers=self.teacher)
        self.assertEqual(stale.status_code, 502)





    def test_legacy_run_remains_on_sdk_route(self):
        expected = {"status": "completed", "commandsExecuted": 1}
        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "execute_robot_program", return_value=expected
        ) as execute_sdk:
            response = self.client.post(
                "/api/run",
                headers=self.teacher,
                json={"code": "robot.walk(1)"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)
        execute_sdk.assert_called_once_with(
            "robot.walk(1)",
            arm_motion_provider=server.get_published_arm_workspace,
            safe_mode=False,
            safe_mode_stop_margin_m=server.SAFE_MODE_STOP_MARGIN_METERS,
            prepare_locomotion=False,
            include_command_events=False,
        )



    def test_planner_request_queue_preserves_reviewable_mode_waypoints_and_code(self):
        planner_request = {
            "planner_mode": "sensor_corrected",
            "planner_label": "Checkpoint route",
            "planner_waypoints": [{"x": 1, "y": -0.5}, {"x": 2, "y": 1}],
            "route_variants": {"initial": "robot.walktime(2.5)", "corrected": ""},
            "selected_variant": "initial",
        }
        response = self.client.post(
            "/api/classroom/submit-code",
            headers=self.student,
            json={
                "name": "checkpoint-route",
                "code": "robot.walktime(2.5)",
                "controller_version": "legacy",
                "planner_request": planner_request,
            },
        )

        self.assertEqual(response.status_code, 200)
        item = response.json()["item"]
        self.assertEqual(item["code"], "robot.walktime(2.5)")
        self.assertEqual(item["planner_request"]["planner_mode"], "sensor_corrected")
        self.assertEqual(len(item["planner_request"]["planner_waypoints"]), 2)
        self.assertEqual(server.list_queue_items()[0]["planner_request"], item["planner_request"])
        with patch.object(
            server,
            "run_checkpointed_planner",
            return_value={"status": "completed", "correctedCode": "robot.walktime(2.5)"},
        ) as run_checkpointed:
            queue_run = self.client.post(
                "/api/classroom/run-next",
                headers=self.teacher,
                json={"item_id": item["id"]},
            )
        self.assertEqual(queue_run.status_code, 200)
        self.assertEqual(queue_run.json()["item"]["status"], "completed")
        self.assertEqual(run_checkpointed.call_args.args[0].waypoints, planner_request["planner_waypoints"])
        project = queue_run.json()["process"]["saved_project"]
        self.assertEqual(project["username"], "student1")
        self.assertEqual(project["plannerVariants"]["initial"], planner_request["route_variants"]["initial"])
        self.assertEqual(project["plannerVariants"]["corrected"], "robot.walktime(2.5)")
        self.assertEqual(server.list_queue_items()[0]["result_project"]["name"], project["name"])

    def test_queue_snapshot_preserves_project_fields_and_manual_run_uses_submitted_code(self):
        project_snapshot = {
            "name": "student-project",
            "sceneObjects": [{"id": "box-1", "type": "box", "x": 1, "y": 2}],
            "plannerWaypoints": [{"id": "a", "x": 0, "y": 0}, {"id": "b", "x": 1, "y": 0}],
            "generatedCode": "robot.walktime(1)",
            "plannerMode": "manual",
            "plannerLabel": "student route",
            "plannerVariants": {"initial": "robot.walktime(1)", "corrected": "", "final": ""},
            "selectedPlannerVariant": "initial",
        }
        planner_request = {
            "planner_mode": "manual",
            "planner_label": "student route",
            "planner_waypoints": [{"x": 0, "y": 0}, {"x": 1, "y": 0}],
            "route_variants": {"initial": "robot.walktime(1)"},
            "selected_variant": "initial",
        }
        submitted = self.client.post(
            "/api/classroom/submit-code",
            headers=self.student,
            json={
                "name": "manual-route",
                "code": "robot.walktime(1)",
                "controller_version": "legacy",
                "planner_request": planner_request,
                "project_snapshot": project_snapshot,
            },
        )
        self.assertEqual(submitted.status_code, 200)
        item = submitted.json()["item"]
        self.assertEqual(item["project_snapshot"], project_snapshot)
        self.assertEqual(server.list_queue_items()[0]["project_snapshot"], project_snapshot)

        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server,
            "execute_robot_program",
            return_value={"status": "completed", "commandsExecuted": 1},
        ) as execute_sdk:
            approved = self.client.post(
                "/api/classroom/run-next",
                headers=self.teacher,
                json={"item_id": item["id"]},
            )

        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["item"]["status"], "completed")
        execute_sdk.assert_called_once_with(
            "robot.walktime(1)",
            arm_motion_provider=server.get_published_arm_workspace,
            safe_mode=False,
            safe_mode_stop_margin_m=server.SAFE_MODE_STOP_MARGIN_METERS,
        )
        self.assertEqual(server.list_queue_items()[0]["status"], "completed")

    def test_teacher_stop_during_queue_run_keeps_item_paused(self):
        submitted = self.client.post(
            "/api/classroom/submit-code",
            headers=self.student,
            json={"name": "stoppable", "code": "robot.walktime(1)"},
        )
        item = submitted.json()["item"]

        def stop_during_execution(code, **_kwargs):
            server.set_queue_item_status(item["id"], "paused")
            raise server.HTTPException(status_code=409, detail="Robot program stopped by teacher.")

        with patch.object(server, "ensure_sdk_motion_available"), patch.object(
            server, "execute_robot_program", side_effect=stop_during_execution
        ):
            response = self.client.post(
                "/api/classroom/run-next",
                headers=self.teacher,
                json={"item_id": item["id"]},
            )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(server.list_queue_items()[0]["status"], "paused")

    def test_autonomous_queue_status_tracks_linked_navigation_operation(self):
        submitted = self.client.post(
            "/api/classroom/submit-code",
            headers=self.student,
            json={
                "name": "autonomous-route",
                "code": "",
                "controller_version": "legacy",
                "planner_request": {
                    "planner_mode": "autonomous",
                    "planner_waypoints": [],
                    "route_variants": {},
                    "navigation": {
                        "map_id": "classroom",
                        "version": "map-v2",
                        "frame_id": "map",
                        "planner_mode": "live",
                        "waypoints": [{"x": 1, "y": 2}],
                    },
                },
            },
        )
        item = submitted.json()["item"]
        with patch.object(
            server,
            "start_navigation",
            return_value={"status": "accepted", "operation_id": "nav-queue-linked"},
        ) as start_navigation:
            approved = self.client.post(
                "/api/classroom/run-next",
                headers=self.teacher,
                json={"item_id": item["id"]},
            )

        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["item"]["status"], "running")
        self.assertEqual(start_navigation.call_args.args[0].queue_item_id, item["id"])
        server.save_navigation_operation(
            {"operation_id": "nav-queue-linked", "status": "running"},
            "teacher",
            {"queue_item_id": item["id"]},
        )
        with patch.object(
            server,
            "navigation_operation_status",
            return_value={
                "operation_id": "nav-queue-linked",
                "status": "succeeded",
                "path_trace": [
                    {"x": 0.0, "y": 0.0, "yaw_rad": 0.0, "frame_id": "map"},
                    {"x": 1.0, "y": 0.0, "yaw_rad": 0.0, "frame_id": "map"},
                ],
                "path_trace_truncated": False,
                "path_trace_error": None,
            },
        ):
            operation = self.client.get(
                "/api/navigation/operation/nav-queue-linked",
                headers=self.teacher,
            )

        self.assertEqual(operation.status_code, 200)
        self.assertEqual(operation.json()["status"], "completed")
        project = operation.json()["saved_project"]
        self.assertEqual(project["username"], "student1")
        self.assertEqual(project["plannerMode"], "autonomous")
        self.assertNotIn("initial", project["plannerVariants"])
        self.assertEqual(server.list_queue_items()[0]["status"], "completed")
        self.assertEqual(server.list_queue_items()[0]["result_project"]["name"], project["name"])

    def test_truncated_autonomous_trace_does_not_create_project(self):
        item = server.insert_queue_item("student1", "truncated-route", "")
        server.set_queue_item_status(item["id"], "running")
        server.save_navigation_operation(
            {"operation_id": "nav-truncated", "status": "running"},
            "teacher",
            {"queue_item_id": item["id"]},
        )
        with patch.object(
            server,
            "navigation_operation_status",
            return_value={
                "operation_id": "nav-truncated",
                "status": "succeeded",
                "path_trace": [],
                "path_trace_truncated": True,
                "path_trace_error": "feedback trace was truncated",
            },
        ):
            operation = self.client.get(
                "/api/navigation/operation/nav-truncated",
                headers=self.teacher,
            )

        self.assertEqual(operation.status_code, 200)
        self.assertNotIn("saved_project", operation.json())
        self.assertIsNone(server.list_queue_items()[0]["result_project"])
        self.assertEqual(server.list_queue_items()[0]["status"], "completed")

    def test_planner_request_rejects_invalid_autonomous_map_goals(self):
        response = self.client.post(
            "/api/classroom/submit-code",
            headers=self.student,
            json={
                "name": "bad-autonomous-route",
                "code": "",
                "planner_request": {
                    "planner_mode": "autonomous",
                    "navigation": {
                        "map_id": "classroom",
                        "version": "v1",
                        "frame_id": "map",
                        "planner_mode": "live",
                        "waypoints": [{"x": 1001, "y": 2}],
                    },
                },
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("outside the accepted finite coordinate range", response.json()["detail"])



if __name__ == "__main__":
    unittest.main()
