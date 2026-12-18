import hashlib
import hmac
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tests.portable_temp import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from alpha_research.application.queries.data_profiles import DataProfiles
from alpha_research.knowledge.field_profiles import FieldProfileRepository, catalog_profile
from alpha_research.state.store import atomic_write_json


class DataProfilesQueryTests(unittest.TestCase):
    def test_account_scoped_catalog_and_profile_read_only(self):
        with TemporaryDirectory() as root:
            root = Path(root).resolve()
            knowledge, state = root / "knowledge", root / "state"
            knowledge.mkdir()
            (state / "platform").mkdir(parents=True)
            key, profile_key = b"a" * 32, b"b" * 32
            (knowledge / ".catalog-snapshot-key").write_bytes(key)
            (state / "platform/.catalog-snapshot-key").write_bytes(profile_key)
            account = hmac.new(key, b"reader", hashlib.sha256).hexdigest()
            profile_account = hmac.new(profile_key, b"reader", hashlib.sha256).hexdigest()
            now = datetime.now(timezone.utc)
            scope = {"region": "USA", "delay": 1, "universe": "TOP3000"}
            runtime = SimpleNamespace(snapshot_root=knowledge, state_root=state,
                client=SimpleNamespace(catalog_account="reader", base_url="https://api.worldquantbrain.com"))
            field = {"id": "x", "type": "MATRIX", "dataset": {"id": "analyst10"}, "description": "x description", "coverage": 0.8,
                     "dateCreated": "2026-07-01", "themes": [], "userCount": 81, "pyramidMultiplier": 1.5,
                     "publicationLag": 0}
            fields = knowledge / "data_fields/USA/1/TOP3000/analyst10.json"
            group_field = {"id": "group", "type": "GROUP", "dataset": {"id": "analyst10"}, "description": "Group classification"}
            foreign_field = {"id": "z", "type": "MATRIX", "dataset": {"id": "fundamental6"}}
            missing_description = {"id": "y", "type": "MATRIX", "dataset": {"id": "analyst10"}}
            meta = {**scope, "instrument_type": "EQUITY", "account_namespace": account,
                    "complete": True, "count": 4, "fetched_at": now.isoformat()}
            atomic_write_json(fields, {"metadata": {**meta, "dataset": "analyst10",
                "source": runtime.client.base_url + "/data-fields"}, "fields": [field, group_field, foreign_field, missing_description]})
            repo = FieldProfileRepository(knowledge, account_namespace=profile_account,
                        dataset_id="analyst10", scope=scope)
            profile = catalog_profile(field)
            profile["diagnostics"]["value_bounds"] = {"status": "PARTIAL", "units": "ratio"}
            _, digest, _ = repo.get_or_create(field, profile=profile)
            with patch("alpha_research.application.queries.data_profiles.ProjectLayout.discover",
                       return_value=SimpleNamespace(catalog_root=lambda state_root: state_root / "knowledge")):
                query = DataProfiles(runtime)
            self.assertEqual(query.profile_root, knowledge)
            self.assertEqual(query.query(kind="scopes")["total"], 1)
            dataset_page = query.query(kind="datasets", region="USA", delay=1,
                                        universe="TOP3000", page=1, page_size=1)
            self.assertEqual(dataset_page["total"], 1)
            self.assertEqual([row["id"] for row in dataset_page["items"]], ["analyst10"])
            self.assertNotIn("datasets", dataset_page)
            field_rows = query.query(kind="fields")
            self.assertNotIn("datasets", field_rows)
            row = next(item for item in field_rows["items"] if item["id"] == "x")
            group_row = next(item for item in field_rows["items"] if item["id"] == "group")
            self.assertEqual(field_rows["prestudy_field_count"], 1)
            self.assertTrue(row["prestudy_eligible"])
            self.assertEqual(row["date_created"], "2026-07-01")
            self.assertEqual(row["user_count"], 81)
            self.assertEqual(row["pyramid_multiplier"], 1.5)
            self.assertEqual(row["publication_lag"], 0)
            from alpha_research.state.fingerprint import fingerprint_json
            projected = query.merge_catalog_fields({
                "scope": scope, "partition_dataset_id": "analyst10",
                "items": [{"id": "x", "type": "MATRIX", "definition_sha256": fingerprint_json(field)}],
            })["items"][0]
            for key in ("diagnostics", "profile_scope", "publication_lag", "profile_sha256"):
                self.assertEqual(projected[key], row[key])
            self.assertEqual(row["themes"], [])
            self.assertEqual(row["prestudy_index"], 0)
            self.assertFalse(group_row["prestudy_eligible"])
            missing_row = next(item for item in field_rows["items"] if item["id"] == "y")
            self.assertFalse(missing_row["prestudy_eligible"])
            self.assertNotIn("z", {item["id"] for item in field_rows["items"]})
            self.assertIsNone(group_row["prestudy_index"])
            self.assertEqual(row["profile_sha256"], digest)
            self.assertEqual(row["profile_scope"], {**scope, "decay": 0, "neutralization": "NONE",
                "instrument_type": "EQUITY", "language": "FASTEXPR", "visualization": False})
            self.assertEqual(row["diagnostics"]["value_bounds"]["status"], "PARTIAL")
            self.assertEqual(row["diagnostics"]["distribution_shape"]["status"], "UNKNOWN")
            self.assertEqual(query.query(kind="fields", q="absent")["items"], [])
            self.assertEqual([r["id"] for r in query.query(kind="fields", filters={"coverage_min":"80"})["items"]], ["x"])
            self.assertEqual(query.query(kind="fields", filters={"alpha_count_max":"0"})["total"], 0)
            self.assertEqual(query.query(kind="fields", field_type="GROUP")["total"], 1)
            with self.assertRaises(ValueError):
                query.query(kind="fields", filters={"coverage_min":"90", "coverage_max":"80"})
            with patch("alpha_research.application.queries.data_profiles.ProjectLayout.discover",
                       return_value=SimpleNamespace(catalog_root=lambda state: knowledge)):
                self.assertEqual(DataProfiles(runtime, now=now+timedelta(days=8))
                                 .query(kind="fields")["status"], "STALE")
            with self.assertRaises(ValueError):
                query.query(kind="fields", dataset_id="../outside")
            # No namespace key is created or cross-account record exposed.
            runtime.client.catalog_account = "different"
            self.assertEqual(DataProfiles(runtime, profile_root=knowledge).query(kind="scopes")["items"], [])
