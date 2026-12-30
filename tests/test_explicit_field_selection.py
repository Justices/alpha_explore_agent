"""Exact diagnostic field selection uses definitions, never ordinal fallback."""
import json
import unittest

from alpha_research.domain.field_selection import field_refs
from alpha_research.domain.requests import RegularRequest, request_record
from alpha_research.state.fingerprint import fingerprint_json
from tests.postgresql_instance import checkpoint_evidence


class ExplicitFieldSelectionTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{"id": "a", "type": "MATRIX"}, {"id": "b", "type": "VECTOR"}, {"id": "c", "type": "MATRIX"}]
        self.refs = [("c", fingerprint_json(self.rows[2])), ("a", fingerprint_json(self.rows[0]))]
        self.scope = {"region": "USA", "delay": 1, "universe": "TOP3000"}

    def test_bounded_selection_contract(self):
        params = dict(objective="prestudy", dataset_ids=("d1",), mode="field_prestudy",
                      max_batches=1, max_simulations=24, **self.scope)
        request = RegularRequest(**params, prestudy_fields=self.refs)
        self.assertEqual(request.prestudy_fields, tuple(sorted(self.refs)))
        with self.assertRaises(ValueError):
            RegularRequest(**params, prestudy_fields=self.refs, prestudy_offset=0, prestudy_count=2)
        with self.assertRaises(ValueError):
            field_refs([self.refs[0], self.refs[0]])
        old = RegularRequest(**params, prestudy_offset=0, prestudy_count=2)
        self.assertNotIn("prestudy_fields", request_record(old))
        frozen=checkpoint_evidence(request=request_record(request))["request"]
        self.assertEqual(frozen["mode"],"field_prestudy")
        self.assertEqual(frozen["max_simulations"],24)
        self.assertEqual(field_refs(frozen["prestudy_fields"]),request.prestudy_fields)

    def test_explicit_request_identity_survives_json_readback(self):
        request = RegularRequest(
            objective="prestudy", dataset_ids=("d1",), mode="field_prestudy",
            max_batches=1, max_simulations=24, prestudy_fields=self.refs,
            **self.scope,
        )
        record = request_record(request)
        self.assertEqual(record, json.loads(json.dumps(record)))
