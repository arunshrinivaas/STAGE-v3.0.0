"""Test suite for Device Intelligence, Calendar Integration, Reminders, and Local MCP Bridge."""
import os
import tempfile
import unittest
from datetime import datetime, timezone
from app.database import init_db
from app.services.seed_data import seed_database
from app.services.reminder_service import (
    sync_user_reminders_from_platform_state,
    list_user_reminders,
    reschedule_reminder,
    update_reminder_status,
    create_custom_reminder,
)
from app.mcp_server.device_bridge import (
    CalendarEventRequest,
    LocalReminderRequest,
    MapsNavRequest,
    PairedDeviceContext,
    SharePassRequest,
    confirm_pairing_challenge,
    create_calendar_event,
    create_local_reminder,
    issue_device_consent,
    issue_pairing_challenge,
    open_maps_navigation,
    reset_bridge_state_for_tests,
    share_pass,
    companion_app,
)
from fastapi.testclient import TestClient

class TestDeviceIntelligenceAndBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmpdir = tempfile.TemporaryDirectory()
        cls._prev_db_path = os.environ.get("DATABASE_PATH")
        os.environ["DATABASE_PATH"] = os.path.join(cls._tmpdir.name, "device_intel_test.db")
        init_db()
        seed_database()

    @classmethod
    def tearDownClass(cls):
        if cls._prev_db_path is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = cls._prev_db_path
        cls._tmpdir.cleanup()

    def setUp(self):
        reset_bridge_state_for_tests()
        self.client = TestClient(companion_app)
        self.user_id = "usr-aarav"
        self.device_id = "dev-test-1"
        ch = issue_pairing_challenge(
            user_id=self.user_id,
            device_id=self.device_id,
            client_name="Test Client",
        )
        confirm_pairing_challenge(challenge_id=ch["challenge_id"], user_id=self.user_id)
        pair_res = self.client.post(
            "/pair",
            json={
                "client_name": "Test Client",
                "session_id": "sess-setup",
                "user_id": self.user_id,
                "device_id": self.device_id,
                "challenge_id": ch["challenge_id"],
                "challenge_secret": ch["challenge_secret"],
            },
        )
        self.bridge_token = pair_res.json()["bridge_token"]
        self.device_ctx = PairedDeviceContext(device_id=self.device_id, user_id=self.user_id)

    def test_local_bridge_health(self):
        """Test that device bridge reports loopback isolation and supported capabilities."""
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["loopback_only"])
        self.assertIn("calendar_event_creation", data["supported_capabilities"])
        self.assertIn("maps_navigation_deeplink", data["supported_capabilities"])

    def test_local_bridge_pairing(self):
        """Test challenge-based pairing rejects unauthenticated calls and issues per-device token."""
        unauth = self.client.post("/pair", json={"client_name": "Test Client", "session_id": "sess-test"})
        self.assertEqual(unauth.status_code, 401)

        challenge = issue_pairing_challenge(
            user_id=self.user_id,
            device_id="dev-test-pair",
            client_name="Test Client",
        )
        confirm_pairing_challenge(challenge_id=challenge["challenge_id"], user_id=self.user_id)
        res = self.client.post(
            "/pair",
            json={
                "client_name": "Test Client",
                "session_id": "sess-test-pair",
                "user_id": self.user_id,
                "device_id": "dev-test-pair",
                "challenge_id": challenge["challenge_id"],
                "challenge_secret": challenge["challenge_secret"],
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "paired")
        self.assertTrue(data["bridge_token"].startswith("stg_dev_"))
        self.assertEqual(data["device_id"], "dev-test-pair")

    def test_calendar_event_creation_with_consent(self):
        """Test calendar event creation generates valid RFC 5545 iCal and deep links with verifiable consent."""
        action_payload = {
            "title": "Sitar & Cello Recital",
            "start_iso": "2026-11-28T19:30:00+05:30",
            "end_iso": None,
            "location": "The Vault Amphitheater, Kolkata",
            "description": "Acoustic recital booking",
        }
        consent = issue_device_consent(
            user_id=self.user_id,
            device_id=self.device_id,
            tool_name="device_create_calendar_event",
            payload=action_payload,
        )
        res = self.client.post(
            "/tools/device_create_calendar_event",
            headers={"X-STAGE-Bridge-Token": self.bridge_token},
            json={**action_payload, "consent_id": consent["consent_id"]},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "success")
        self.assertIn("BEGIN:VCALENDAR", data["ics_payload"])
        self.assertIn("SUMMARY:Sitar & Cello Recital", data["ics_payload"])
        self.assertIn("calendar.google.com", data["deep_links"]["google_calendar"])
        self.assertIn("outlook.live.com", data["deep_links"]["outlook_web"])

    def test_calendar_event_creation_requires_consent(self):
        """Test calendar event creation is blocked if verifiable consent_id is missing (even with boolean True)."""
        res = self.client.post(
            "/tools/device_create_calendar_event",
            headers={"X-STAGE-Bridge-Token": self.bridge_token},
            json={
                "title": "Unauthorized Event",
                "start_iso": "2026-11-28T19:30:00+05:30",
                "location": "Somewhere",
                "description": "",
                "user_consent_granted": True,
            },
        )
        self.assertEqual(res.status_code, 400)

    def test_maps_navigation_sanitization(self):
        """Test map navigation deep links are properly URL-encoded and sanitized."""
        action_payload = {
            "venue_name": "The Vault Amphitheater",
            "address": "12 Strand Road",
            "city": "Kolkata",
        }
        consent = issue_device_consent(
            user_id=self.user_id,
            device_id=self.device_id,
            tool_name="device_open_maps_navigation",
            payload=action_payload,
        )
        res = self.client.post(
            "/tools/device_open_maps_navigation",
            headers={"X-STAGE-Bridge-Token": self.bridge_token},
            json={**action_payload, "consent_id": consent["consent_id"]},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "success")
        self.assertIn("maps.apple.com", data["apple_maps_url"])
        self.assertIn("The%20Vault%20Amphitheater", data["apple_maps_url"])

    def test_pass_sharing_payload(self):
        """Test Web Share API payload construction."""
        action_payload = {
            "booking_code": "STG-8821-KOL",
            "verification_url": "http://localhost:3000/verify-pass?token=test_tok",
            "event_title": "Echoes of the Ghats",
        }
        consent = issue_device_consent(
            user_id=self.user_id,
            device_id=self.device_id,
            tool_name="device_share_pass",
            resource_id="STG-8821-KOL",
            payload=action_payload,
        )
        res = self.client.post(
            "/tools/device_share_pass",
            headers={"X-STAGE-Bridge-Token": self.bridge_token},
            json={**action_payload, "consent_id": consent["consent_id"]},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["share_data"]["url"], "http://localhost:3000/verify-pass?token=test_tok")

    def test_reminder_sync_deduplication(self):
        """Test syncing reminders from platform state is idempotent with dedup_key."""
        count1 = sync_user_reminders_from_platform_state(user_id=self.user_id, role="performer")
        count2 = sync_user_reminders_from_platform_state(user_id=self.user_id, role="performer")
        # Second sync must not insert duplicate reminders
        self.assertEqual(count2, 0)

        reminders = list_user_reminders(user_id=self.user_id)
        self.assertGreaterEqual(reminders["total"], 1)
        self.assertIn("Asia/Kolkata", reminders["timezone"])

    def test_reminder_reschedule_and_completion(self):
        """Test updating reminder date, time, and marking as completed."""
        rem = create_custom_reminder(
            user_id=self.user_id,
            title="Soundcheck Rehearsal",
            target_date="2026-11-28",
            target_time="17:00",
            venue="Vault Amphitheater",
        )
        rem_id = rem["id"]

        # Reschedule
        success_resched = reschedule_reminder(rem_id, self.user_id, "2026-11-29", "18:00")
        self.assertTrue(success_resched)

        # Complete
        success_complete = update_reminder_status(rem_id, self.user_id, "completed")
        self.assertTrue(success_complete)

        rem_list = list_user_reminders(self.user_id)
        completed_ids = [r["id"] for r in rem_list["completed"]]
        self.assertIn(rem_id, completed_ids)

if __name__ == "__main__":
    unittest.main()

