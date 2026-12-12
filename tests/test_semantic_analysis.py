"""Offline semantic profile packet, source and cache tests."""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.state.store import read_json, atomic_write_json
from alpha_research.workflows.regular.errors import ResearchError, BatchRecoveryRequired
from alpha_research.workflows.regular.semantic_analysis import (
    DATASET_ATTRIBUTES, FIELD_ATTRIBUTES, prepare_semantics, load_semantics, semantic_inputs,
    validate_record,
)


def context(batch, count=10):
    return SimpleNamespace(batch_dir=batch, dataset_id="analyst", research_id=batch.name,
        scope={"region": "USA", "delay": 1, "universe": "TOP3000"},
        dataset_selection={"description": "Analyst earnings forecasts and revisions"},
        fields=[{"id": f"f{i}", "type": "MATRIX", "description": f"Earnings forecast {i}",
                 "units": "USD"} for i in range(count)])


def decision(task, request, **kwargs):
    if task == "analyze_dataset_semantics":
        response = {"dataset": {"description_excerpt": "Analyst earnings forecasts",
                    "interpretation": "Expected earnings", "uncertainties": ["Publication lag unknown"],
                    "attributes": {key: None for key in DATASET_ATTRIBUTES}}}
    else:
        response = {"fields": [{"field_id": row["id"], "description_excerpt": row["description"],
                     "semantic_role": "expectation", "signal_use": "signal",
                     "interpretation": "Forecast level", "uncertainties": ["Horizon unknown"],
                     "attributes": {**dict.fromkeys(FIELD_ATTRIBUTES),
                                    "unit": {"value": row["units"], "source_key": "units"}}}
                    for row in request["fields"]]}
    return SimpleNamespace(decision=response, call_id=task + str(request.get("round_index", 0)),
                           identity=SimpleNamespace(session_id="test-session"))


class SemanticAnalysisTests(unittest.TestCase):
    def test_full_pool_packets_and_same_source_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            profile, sha = prepare_semantics(first, model, None)
            self.assertEqual(len(profile["fields"]), 10)
            self.assertEqual([len(c.args[1]["fields"]) for c in model.decide.call_args_list], [10, 8, 2])
            self.assertEqual(load_semantics(first, sha), profile)
            model.reset_mock()
            second = context(Path(directory) / "b")
            self.assertEqual(prepare_semantics(second, model, None), (profile, sha))
            model.decide.assert_not_called()
            second = context(Path(directory) / "c")
            second.fields[0]["description"] = "Changed forecast"
            prepare_semantics(second, model, None)
            self.assertEqual(model.decide.call_count, 3)

    def test_stop_resumes_at_original_packet(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None, stopped=lambda: model.decide.call_count >= 2)
            record = read_json(first.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(len(record["profile"]["fields"]), 8)
            model.reset_mock()
            profile, sha = prepare_semantics(first, model, None)
            self.assertEqual(model.decide.call_count, 1)
            self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f8", "f9"])
            self.assertEqual(load_semantics(first, sha), profile)

    def test_unknown_is_explicit_and_forged_metadata_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a", count=1)
            model = Mock()
            model.decide.side_effect = decision
            profile, sha = prepare_semantics(first, model, None)
            self.assertIsNone(profile["fields"][0]["attributes"]["forecast_horizon"])
            path = first.batch_dir / "dataset_semantic_profile.json"
            record = read_json(path)
            record["profile"]["fields"][0]["attributes"]["unit"]["value"] = "EUR"
            with self.assertRaises(ResearchError):
                validate_record(record, semantic_inputs(first), complete=True)
            atomic_write_json(path, record)
            with self.assertRaises(BatchRecoveryRequired):
                load_semantics(first, sha)

    def test_missing_source_stops_before_model(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            first.dataset_selection["description"] = None
            model = Mock()
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None)
            model.decide.assert_not_called()


if __name__ == "__main__":
    unittest.main()
