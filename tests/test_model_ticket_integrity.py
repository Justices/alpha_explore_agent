"""A changed model ticket may neither reveal evidence nor settle a call."""

from tests.model_case import ModelCase


class ModelTicketIntegrityTests(ModelCase):
    def test_settled_ticket_cannot_be_forged(self):
        self.route()
        changes = (
            ("session_id", "bad-manifest"),
            ("position_key", "other"),
            ("call_id", "f" * 32),
            ("batch_id", "another-batch"),
            ("research_id", "foreign"),
            ("invocation_sha", "1" * 64),
            ("audit_id", "./external"),
            ("session_id", "f" * 32),
            ("launch_id", "not-the-owner"),
            ("call_id", None),
            ("reservation_no", -1),
            ("unrecognized", "field"),
            ("version", 99),
            ("call_id", "../id"),
            ("reservation_no", 99999),
        )
        for field, value in changes:
            with self.subTest(field=field, value=value):
                self.forged(field, value)
        for field in ("position_key", "batch_id", "session_id", "invocation_sha", "research_id"):
            with self.subTest(missing=field):
                self.forged(field, drop=True)
        self.assertEqual(self.totals()["calls"], 1)

    def test_pending_ticket_cannot_be_forged(self):
        self.route()
        changes = (
            ("research_id", "other"),
            ("invocation_sha", "2" * 64),
            ("session_id", "0" * 32),
            ("batch_id", "redirect"),
            ("call_id", "changed"),
            ("position_key", "field/2"),
            ("batch_id", None),
            ("reservation_no", 10),
        )
        for field, value in changes:
            with self.subTest(field=field, value=value):
                self.forged(field, value, pending=True)
        self.assertEqual(self.totals()["calls"], 1)
