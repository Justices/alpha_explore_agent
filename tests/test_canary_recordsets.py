"""Regression contracts for canary recordsets."""


from unittest.mock import Mock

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
        for bad in (dict(regular="other"),dict(settings={**self.settings_input,"region":"EUR"})):
            with self.assertRaises(CanaryError): a._verify_alpha(self.save({**self.details,**bad}),"TESTALPHA")

    def test_recordset_http_unavailability_is_not_fabricated(self):
        self.assertEqual(self.observe(record=403)["recordsets"]["coverage"],{"status":"UNAVAILABLE","http_status":403})

    def test_invalid_read_path_blocked_without_request(self):
        transport=Mock()
        for path in ("/simulations","/alphas/x/recordsets/../tags","/alphas/A?x"):
            with self.assertRaises(CanaryError):a._get(transport,path)
        transport.request.assert_not_called()

    def test_manifest_or_prior_evidence_unchanged_and_report_is_immutable(self):
        self.immutable(recordsets=self.observe()["recordsets"])

    def test_read_permission_is_explicit_cli_default_deny(self):
        self.assertFalse(self.client.calls)
        self.assertEqual(self.observe(index=401)["index"]["status"],"UNAVAILABLE")
        self.assertFalse(self.client.calls)
