"""Test the maintenance HTTP boundary without any external network or DB."""
import json
import unittest
from unittest.mock import Mock

from backend.mobster.video_maintenance_trigger import VideoMaintenanceTrigger


class ScheduledMaintenanceTests(unittest.TestCase):
    token = "ab" * 32

    def setUp(self):
        self.schedule = Mock(return_value=True)
        self.trigger = VideoMaintenanceTrigger(self.schedule, self.token, enabled=True)

    def invoke(self, trigger=None, **changes):
        environ = {"REQUEST_METHOD": "POST", "HTTP_AUTHORIZATION": "Bearer " + self.token}
        environ.update(changes)
        response = []
        body = (trigger or self.trigger)(environ, lambda status, headers: response.append((status, dict(headers))))
        status, headers = response[0]
        self.assertEqual(headers["Cache-Control"], "no-store")
        return status, json.loads(body[0]), headers

    def test_disabled_or_bad_secret(self):
        for candidate in (VideoMaintenanceTrigger(self.schedule, self.token),
                          VideoMaintenanceTrigger(self.schedule, None, enabled=True),
                          VideoMaintenanceTrigger(self.schedule, "weak", enabled=True)):
            self.assertEqual(self.invoke(candidate)[0], "404 Not Found")
        self.schedule.assert_not_called()

    def test_unauthorized(self):
        for header in ("", "Bearer " + "cd"*32, "Bearer " + "é"*64, "Basic " + self.token):
            self.assertEqual(self.invoke(HTTP_AUTHORIZATION=header)[0], "401 Unauthorized")
        self.schedule.assert_not_called()

    def test_only_bodyless_post(self):
        self.assertEqual(self.invoke(REQUEST_METHOD="GET")[0], "405 Method Not Allowed")
        self.assertEqual(self.invoke(QUERY_STRING="q=example")[0], "400 Bad Request")
        self.assertEqual(self.invoke(CONTENT_LENGTH="5")[0], "400 Bad Request")
        self.assertEqual(self.invoke(HTTP_TRANSFER_ENCODING="chunked")[0], "400 Bad Request")
        self.schedule.assert_not_called()

    def test_authorized_acceptance_is_not_completion(self):
        status, data, _ = self.invoke()
        self.assertEqual((status, data), ("202 Accepted", {"status": "scheduled"}))
        self.schedule.assert_called_once_with()

    def test_cooldown(self):
        self.schedule.return_value = False
        status, data, headers = self.invoke()
        self.assertEqual((status, data), ("429 Too Many Requests", {"status": "cooldown"}))
        self.assertEqual(headers["Retry-After"], "3600")

    def test_failure_is_generic(self):
        self.schedule.side_effect = RuntimeError("private detail")
        status, data, _ = self.invoke()
        self.assertEqual((status, data), ("503 Service Unavailable", {"status": "unavailable"}))
