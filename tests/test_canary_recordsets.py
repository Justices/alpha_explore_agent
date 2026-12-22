"""Regression contracts for canary recordsets."""


from unittest.mock import Mock, patch

from alpha_research.workflows.regular.canary import assessment as a
from alpha_research.workflows.regular.canary.service import CanaryError
from tests.canary_case import CanaryCase


class CanaryRecordsetsTests(CanaryCase):
    def test_real_pinned_alpha_id_is_accepted_and_paths_remain_constrained(self):
        self.details["id"]="kqWg89rL"
        self.assertEqual(self.observe()["details"]["id"],"kqWg89rL")
        self.assertTrue(all(call.args[1].startswith("/alphas/kqWg89rL") for call in self.transport.request.call_args_list))

    def test_get_only_capture_pins_alpha_and_retains_unaltered_schema(self):
        observation=self.observe()
        self.assertEqual(observation["recordsets"]["coverage"]["data"],self.record)
        self.assertEqual(self.transport.request.call_count,3)
        self.assertFalse(observation["simulation_authorized"])

    def test_wrong_expression_or_scope_rejected_before_recordset_reads(self):
        for changes, reason in (({"regular": "other"}, "expression"), ({"settings": {}}, "scope"),
                                ({"settings": dict(self.settings_input, region="EUR")}, "scope")):
            with self.subTest(changes=changes), patch.dict(self.details, changes):
                with self.assertRaisesRegex(CanaryError, reason):
                    self.observe()
                self.transport.request.assert_called_once_with("GET", "/alphas/TESTALPHA")

    def test_recordset_http_unavailability_is_not_fabricated(self):
        self.assertEqual(self.observe(record=403)["recordsets"]["coverage"],{"status":"UNAVAILABLE","http_status":403})

    def test_invalid_read_path_blocked_without_request(self):
        transport=Mock()
        for path in ("/simulations","/alphas/x/recordsets/../tags","/alphas/A?x"):
            with self.assertRaises(CanaryError):a._get(transport,path)
        transport.request.assert_not_called()

    def test_manifest_or_prior_evidence_unchanged_and_report_is_immutable(self):
        self.immutable(recordsets=self.observe()["recordsets"])
