"""DB-04. A platform-added setting requires the original member and its exact Alpha."""

from unittest import TestCase
from unittest.mock import Mock

from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.group_receipts import readback


class ReceiptSettingsTests(TestCase):
    def setUp(self):
        self.payload = dict(type="REGULAR", regular="rank(z)", settings=dict(delay=1, decay=0))
        self.settings = dict(self.payload["settings"], maxPosition="OFF")
        self.member = dict(status="COMPLETE", alpha="AA", settings=self.settings)
        self.detail = dict(self.payload, id="AA", settings=dict(self.settings, simulationMode="FULL"))
        self.transport = Mock()
        self.transport.json.return_value = self.detail
        self.packet = dict(group=dict(members=[dict(payload=self.payload, key_sha="one")]),
                           observation=dict(alpha_ids=["AA"], member_responses=[self.member]))

    def test_off_must_match_both_sources_without_altering_request_or_evidence(self):
        result = readback(self.transport, self.packet)
        self.assertEqual(result["details"][0]["settings"]["maxPosition"], "OFF")
        self.assertNotIn("maxPosition", self.payload["settings"])
        for change in (dict(alpha="BB"), dict(status="RUNNING"), dict(settings=None),
                       dict(settings=dict(self.settings, maxPosition="ON")),
                       dict(settings=dict(self.settings, decay=1)), dict(settings=dict(self.settings, testPeriod="P1Y"))):
            with self.subTest(change=change), self.assertRaises(PlatformError):
                self.packet["observation"]["member_responses"] = [{**self.member, **change}]
                readback(self.transport, self.packet)

    def test_detail_changes_or_explicit_request_mismatch_remain_blocked(self):
        for settings in (self.payload["settings"], dict(self.settings, maxPosition="ON"),
                         dict(self.settings, delay=0), dict(self.settings, testPeriod="P1Y")):
            with self.subTest(settings=settings), self.assertRaises(PlatformError):
                self.detail["settings"] = settings
                readback(self.transport, self.packet)
        self.detail["settings"] = self.settings
        self.payload["settings"]["maxPosition"] = "ON"
        with self.assertRaises(PlatformError):
            readback(self.transport, self.packet)
