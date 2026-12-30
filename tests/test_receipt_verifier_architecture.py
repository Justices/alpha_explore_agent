"""Only original readbacks are eligible for qualification."""
from unittest import TestCase
from unittest.mock import Mock

from alpha_research.application.qualification_review import RecordedReviews
from alpha_research.config import default_config


class ReceiptVerifierArchitectureTests(TestCase):
    def test_receipt_verifier_is_a_domain_service(self):
        store = Mock()
        reviews = RecordedReviews(store, default_config(), "a" * 64)
        for status, member in (("UNKNOWN", 1), ("READ_BACK", 0), ("READ_BACK", 2)):
            with self.subTest(status=status, member=member):
                with self.assertRaisesRegex(ValueError, "Verified original result required"):
                    reviews.assess({"status": status, "results": [{}]}, member, Mock(), review_id="r")
        self.assertEqual(store.mock_calls, [])
