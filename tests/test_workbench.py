from tests.runtime_fixture import workbench_runtime, complete_workbench_child
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.store import atomic_write_json
from alpha_research.orchestration.tasks.launch_repository import LaunchRepository
from alpha_research.orchestration.recovery.intent_path import recovery_intent_path
from alpha_research.orchestration.recovery.inspection import RecoveryInspector
from alpha_research.orchestration.recovery.contracts import RecoveryError
from alpha_research.state.writer_lock import SingleWriterLock
from http.server import BaseHTTPRequestHandler
from workbench.api.requests import plan_arguments
from workbench.api.requests import research_arguments
from workbench.http import handler as http_handler
from workbench.http.handler import handler_for
from workbench.application.commands import WorkbenchCommands
from alpha_research.application.research_requests import ResearchRequestResolver
from alpha_research.cli_commands.parser import build_parser
from workbench.persistence.records import WorkbenchRecordConflict
from workbench.persistence.records import _validate_workbench_records
from workbench.persistence.records import load_workbench_records
from workbench.persistence.records import save_workbench_records
from workbench.persistence.records import workbench_revision
import subprocess
import http.client
from contextlib import closing, contextmanager, redirect_stdout
from http.server import ThreadingHTTPServer
from io import StringIO
from types import SimpleNamespace
import json
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
import urllib.error
import urllib.request
from subprocess import CompletedProcess
from unittest.mock import patch

from alpha_research.cli_commands.status import run_status_command
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.pool import policy_hash
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION


class WorkbenchArgumentTests(unittest.TestCase):
    def test_regular_arguments_preserve_user_scope_and_ppa_profile(self):
        workflow, args, primary = research_arguments(
            {
                "workflow": "regular",
                "region": "USA",
                "objective": "quality",
                "dataset_ids": ["analyst10", "fundamental6"],
                "category": "Financial",
                "delay": 1,
                "universe": "TOP3000",
                "max_batches": 2,
                "ppa": True,
            }
        )
        self.assertEqual(workflow, "regular")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "run-campaign",
                "--region=USA",
                "--objective=quality",
                "--max-batches=2",
                "--category=Financial",
                "--delay=1",
                "--universe=TOP3000",
                "--dataset=analyst10",
                "--dataset=fundamental6",
                "--ppa",
            ],
        )

    def test_super_arguments_are_bounded_and_keep_native_scope(self):
        workflow, args, primary = research_arguments(
            {
                "workflow": "super",
                "region": "USA",
                "objective": "selection research",
                "delay": 1,
                "max_iterations": 4,
            }
        )
        self.assertEqual(workflow, "super")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "run-super",
                "--region=USA",
                "--objective=selection research",
                "--max-iterations=4",
                "--delay=1",
            ],
        )

    def test_optimization_requires_source_alpha_and_returns_it_as_primary_id(self):
        workflow, args, primary = research_arguments(
            {
                "workflow": "optimization",
                "alpha_id": "YPaepL9o",
                "objective": "reduce turnover",
                "region": "USA",
                "max_iterations": 3,
            }
        )
        self.assertEqual(workflow, "optimization")
        self.assertEqual(primary, "YPaepL9o")
        self.assertEqual(
            args,
            [
                "run-optimization",
                "--alpha-id=YPaepL9o",
                "--objective=reduce turnover",
                "--max-iterations=3",
                "--region=USA",
            ],
        )

    def test_invalid_workflow_budgets_and_unknown_fields_are_rejected(self):
        invalid = [
            {
                "workflow": "super",
                "region": "USA",
                "objective": "x",
                "max_iterations": 0,
            },
            {
                "workflow": "optimization",
                "alpha_id": "A",
                "objective": "x",
                "max_iterations": 21,
            },
            {
                "workflow": "optimization",
                "alpha_id": "A",
                "objective": "x",
                "surprise": True,
            },
            {"workflow": "super", "region": "USA", "objective": "x", "delay": -1},
            {"workflow": "unknown", "region": "USA", "objective": "x"},
        ]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                research_arguments(request)


class WorkbenchPlanTests(unittest.TestCase):
    def test_regular_plan_keeps_only_explicit_scope_constraints(self):
        workflow, args, primary = plan_arguments(
            {
                "workflow": "regular",
                "region": "USA",
                "dataset_ids": ["analyst10", "fundamental6"],
                "category": "Financial",
                "delay": 1,
                "universe": "TOP3000",
            }
        )
        self.assertEqual(workflow, "regular")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "plan-regular",
                "--region=USA",
                "--delay=1",
                "--dataset=analyst10",
                "--dataset=fundamental6",
                "--category=Financial",
                "--universe=TOP3000",
            ],
        )

    def test_super_plan_uses_native_platform_selection_preflight(self):
        workflow, args, primary = plan_arguments(
            {
                "workflow": "super",
                "region": "USA",
                "objective": "selection research",
                "delay": 1,
            }
        )
        self.assertEqual(workflow, "super")
        self.assertIsNone(primary)
        self.assertEqual(
            args,
            [
                "plan-super",
                "--region=USA",
                "--objective=selection research",
                "--delay=1",
            ],
        )

    def test_optimization_plan_pins_the_source_alpha(self):
        workflow, args, primary = plan_arguments(
            {
                "workflow": "optimization",
                "alpha_id": "YPaepL9o",
                "objective": "reduce turnover",
                "region": "USA",
            }
        )
        self.assertEqual(workflow, "optimization")
        self.assertEqual(primary, "YPaepL9o")
        self.assertEqual(
            args,
            [
                "plan-optimization",
                "--alpha-id=YPaepL9o",
                "--objective=reduce turnover",
                "--region=USA",
            ],
        )

    def test_preflight_rejects_ambiguous_or_unsupported_scope(self):
        invalid = [
            {"workflow": "regular", "region": "USA", "dataset_ids": []},
            {
                "workflow": "regular",
                "region": "USA",
                "dataset_ids": ["analyst10", "analyst10"],
            },
            {"workflow": "regular", "region": "USA", "delay": 0},
            {
                "workflow": "super",
                "region": "USA",
                "objective": "x",
                "dataset_ids": ["analyst10"],
            },
            {"workflow": "optimization", "alpha_id": "A", "surprise": True},
        ]
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                plan_arguments(request)


class WorkbenchRecoveryPathTests(unittest.TestCase):
    def test_recovery_accepts_only_existing_intents_inside_state_root(self):
        with TemporaryDirectory() as root, TemporaryDirectory() as outside:
            intent = (
                Path(root)
                / "state"
                / "research_v1_1"
                / "optimization"
                / "run_simulation_intent.json"
            )
            intent.parent.mkdir(parents=True)
            intent.write_text('{"status":"POSTING"}', encoding="utf-8")
            self.assertEqual(recovery_intent_path(root, str(intent)), intent)
            arbitrary = intent.with_name("report.json")
            arbitrary.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                recovery_intent_path(root, str(arbitrary))
            foreign = Path(outside) / "run_simulation_intent.json"
            foreign.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "之外"):
                recovery_intent_path(root, str(foreign))
            with self.assertRaises(ValueError):
                recovery_intent_path(root, str(intent.parent / ".." / intent.name))

    def test_recovery_inspection_is_read_only_and_rejects_wrong_workflow(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "run_simulation_intent.json"
            record = {
                "workflow": "super",
                "status": "POSTING",
                "request": {},
                "settings": {},
                "run_id": "run-1",
            }
            path.write_text(json.dumps(record), encoding="utf-8")
            coordinator = RecoveryInspector(root)
            self.assertEqual(
                coordinator.inspect_target(path, expected_workflow="super")["status"],
                "RECOVERABLE",
            )
            self.assertFalse(coordinator.journals.root.exists())
            with self.assertRaises(RecoveryError):
                coordinator.inspect_target(path, expected_workflow="optimization")
            record["status"] = "PREPARED"
            path.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaises(RecoveryError):
                coordinator.inspect_target(path, expected_workflow="super")
            self.assertFalse(coordinator.journals.root.exists())

    def test_recovery_inspection_rejects_unsettled_or_changed_journal(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "run_simulation_intent.json"
            path.write_text(
                json.dumps(
                    {
                        "workflow": "optimization",
                        "status": "POSTING",
                        "request": {},
                        "settings": {},
                        "run_id": "run-1",
                    }
                ),
                encoding="utf-8",
            )
            coordinator = RecoveryInspector(root)
            workflow, resolved, _, fingerprint = coordinator.inspect(path.resolve())
            journal = coordinator.journals.path_for(workflow, resolved)
            journal.parent.mkdir(parents=True)
            value = {
                "target_fingerprint": fingerprint,
                "status": "RUNNING",
                "task_id": None,
                "step": None,
            }
            journal.write_text(json.dumps(value), encoding="utf-8")
            self.assertEqual(
                coordinator.inspect_target(path, expected_workflow="optimization")[
                    "status"
                ],
                "BLOCKED",
            )
            value["target_fingerprint"] = "other"
            journal.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaises(RecoveryError):
                coordinator.inspect_target(path, expected_workflow="optimization")


class WorkbenchStatusPolicyTests(unittest.TestCase):
    def test_status_keeps_unqualified_candidate_and_preferred_evaluations_visible(self):
        with TemporaryDirectory() as root:
            root_path = Path(root)
            config = root_path / "config" / "nastu_quant.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps({"scope": {"region": "USA"}}), encoding="utf-8"
            )
            candidate_dir = root_path / "state" / "research_v1_1" / "candidate"
            preferred_dir = root_path / "state" / "research_v1_1" / "preferred"
            candidate_dir.mkdir(parents=True)
            preferred_dir.mkdir(parents=True)
            (candidate_dir / "candidate-1.json").write_text(
                json.dumps(
                    {
                        "candidate_id": "candidate-1",
                        "alpha_id": "ALPHA-1",
                        "workflow": "super",
                        "status": "RA_UNAVAILABLE",
                        "failures": [],
                        "pending": ["ra_checks_unsettled_or_unavailable"],
                        "metrics": {"sharpe": 1.25},
                        "gate_evidence": {"ra_fail_count": None},
                        "updated_at": "2026-11-27T10:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            (preferred_dir / "candidate-1.json").write_text(
                json.dumps(
                    {
                        "candidate_id": "candidate-1",
                        "alpha_id": "ALPHA-1",
                        "workflow": "super",
                        "status": "NOT_PREFERRED",
                        "qualified": False,
                        "pending": ["candidate_not_qualified"],
                        "updated_at": "2026-11-27T10:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            output = StringIO()
            with patch(
                "alpha_research.cli_commands.status.CandidatePool.build_index",
                return_value={
                    "entries": [],
                    "candidate_count": 0,
                    "preferred_count": 0,
                },
            ):
                with redirect_stdout(output):
                    self.assertEqual(
                        run_status_command(
                            SimpleNamespace(config=config),
                            root_path,
                            root_path / "state" / "stop.flag",
                        ),
                        0,
                    )
            report = json.loads(output.getvalue())
            self.assertEqual(len(report["candidate_evaluations"]), 1)
            self.assertEqual(report["global_alpha_pool"]["status"], "available")
            candidate = report["candidate_evaluations"][0]
            self.assertEqual(candidate["alpha_id"], "ALPHA-1")
            self.assertEqual(candidate["candidate_id"], "candidate-1")
            self.assertEqual(candidate["status"], "RA_UNAVAILABLE")
            self.assertEqual(
                candidate["pending"], ["ra_checks_unsettled_or_unavailable"]
            )
            self.assertEqual(candidate["metrics"]["sharpe"], 1.25)
            self.assertEqual(len(report["preferred_evaluations"]), 1)
            self.assertEqual(
                report["preferred_evaluations"][0]["status"], "NOT_PREFERRED"
            )
            self.assertEqual(report["candidates"], [])
            self.assertEqual(report["preferred"], [])

    def test_current_evaluation_is_not_lost_when_history_is_bounded(self):
        with TemporaryDirectory() as root:
            root_path = Path(root)
            folder = root_path / "state" / "research_v1_1" / "candidate"
            folder.mkdir(parents=True)
            for index in range(201):
                identifier = f"candidate-{index:03d}"
                (folder / f"{identifier}.json").write_text(
                    json.dumps(
                        {
                            "candidate_id": identifier,
                            "alpha_id": f"ALPHA-{index}",
                            "workflow": "regular",
                            "status": "RA_UNAVAILABLE",
                            "updated_at": f"{index:03d}",
                        }
                    ),
                    encoding="utf-8",
                )
            output = StringIO()
            with patch(
                "alpha_research.cli_commands.status.CandidatePool.build_index",
                return_value={
                    "entries": [
                        {
                            "alpha_id": "ALPHA-0",
                            "candidate_id": "candidate-000",
                            "candidate_status": "RA_UNAVAILABLE",
                            "preferred_status": "NOT_CANDIDATE",
                        }
                    ]
                },
            ):
                with redirect_stdout(output):
                    self.assertEqual(
                        run_status_command(
                            SimpleNamespace(config=None),
                            root_path,
                            root_path / "state" / "stop.flag",
                        ),
                        0,
                    )
            report = json.loads(output.getvalue())
            self.assertEqual(len(report["candidate_evaluations"]), 200)
            self.assertNotIn(
                "candidate-000",
                {row["candidate_id"] for row in report["candidate_evaluations"]},
            )
            self.assertEqual(
                [
                    row["candidate_id"]
                    for row in report["current_candidate_evaluations"]
                ],
                ["candidate-000"],
            )

    def test_campaign_projection_preserves_scope_budget_and_partial_coverage(self):
        with TemporaryDirectory() as root:
            root_path = Path(root)
            folder = root_path / "state" / "research_v1_1" / "campaign_runs"
            folder.mkdir(parents=True)
            campaign_id = "a" * 32
            first = {
                "dataset_id": "analyst10",
                "region": "USA",
                "delay": 1,
                "universe": "TOP3000",
                "category": "Analyst",
            }
            second = {**first, "universe": "TOP1000"}
            budget = {
                "limits": {"batches": 2},
                "used": {"batches": 1},
                "reserved": {"batches": 1},
            }
            request = {
                "objective": "revision research",
                "region": "USA",
                "dataset_ids": ["analyst10"],
                "category": None,
                "delay": 1,
                "universe": None,
                "max_batches": 2,
                "ppa_profile": False,
            }
            (folder / f"{campaign_id}.json").write_text(
                json.dumps(
                    {
                        "campaign_id": campaign_id,
                        "status": "unresolved",
                        "request": request,
                        "items": [first, second],
                        "completed": [{"item_index": 0}],
                        "active_item": 1,
                        "budget": budget,
                        "subtasks": [],
                        "plan": {
                            "unresolved": [{"reason": "catalog unavailable"}],
                            "unselected_dataset_ids": ["other"],
                        },
                        "error": "evidence missing",
                    }
                ),
                encoding="utf-8",
            )
            output = StringIO()
            with (
                patch(
                    "alpha_research.cli_commands.status.CandidatePool.build_index",
                    return_value={"entries": []},
                ),
                patch(
                    "alpha_research.cli_commands.status.campaign_can_resume",
                    return_value=True,
                ),
            ):
                with redirect_stdout(output):
                    self.assertEqual(
                        run_status_command(
                            SimpleNamespace(config=None),
                            root_path,
                            root_path / "state" / "stop.flag",
                        ),
                        0,
                    )
            row = json.loads(output.getvalue())["campaigns"][0]
            self.assertEqual(row["request"], {
                "region": request["region"],
                "category": request["category"],
                "delay": request["delay"],
                "universe": request["universe"],
                "objective": request["objective"],
                "max_batches": request["max_batches"],
                "ppa_profile": request["ppa_profile"],
                "dataset_ids_count": 1,
            })
            self.assertNotIn("dataset_ids", row["request"])
            self.assertEqual(row["budget"], budget)
            self.assertEqual(row["active_scope"], second)
            self.assertEqual(
                row["coverage"],
                {
                    "eligible_combinations": 2,
                    "completed_combinations": 1,
                    "unexamined_combinations": 1,
                },
            )
            self.assertEqual(row["unselected_dataset_count"], 1)
            self.assertNotIn("unselected_dataset_ids", row)
            self.assertEqual(row["error"], "evidence missing")

    def test_status_projects_optimization_source_and_candidate_metrics_side_by_side(
        self,
    ):
        with TemporaryDirectory() as root:
            root_path = Path(root)
            config = root_path / "config" / "nastu_quant.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps({"scope": {"region": "USA"}}), encoding="utf-8"
            )
            state = root_path / "state" / "research_v1_1"
            snapshot_dir = state / "optimization" / "snapshots"
            source_dir = state / "optimization_source"
            branch_dir = state / "candidate_branch"
            candidate_dir = state / "candidate"
            for folder in (snapshot_dir, source_dir, branch_dir, candidate_dir):
                folder.mkdir(parents=True)
            snapshot = snapshot_dir / "source-1.json"
            snapshot.write_text(
                json.dumps(
                    {
                        "id": "SOURCE",
                        "type": "REGULAR",
                        "settings": {
                            "region": "USA",
                            "delay": 1,
                            "universe": "TOP3000",
                        },
                        "regular": "rank(signal_a)",
                        "is": {"sharpe": 1.0, "turnover": 0.2, "drawdown": 0.1},
                    }
                ),
                encoding="utf-8",
            )
            (source_dir / "source-1.json").write_text(
                json.dumps(
                    {
                        "source_id": "source-1",
                        "alpha_id": "SOURCE",
                        "snapshot_ref": str(snapshot),
                        "status": "captured",
                        "workflow": "optimization",
                    }
                ),
                encoding="utf-8",
            )
            (branch_dir / "branch-1.json").write_text(
                json.dumps(
                    {
                        "branch_id": "branch-1",
                        "workflow": "optimization",
                        "source_alpha_id": "SOURCE",
                        "source_snapshot_ref": str(snapshot),
                        "candidate_alpha_id": "CANDIDATE",
                        "status": "completed",
                        "effective_settings": {
                            "region": "USA",
                            "delay": 1,
                            "universe": "TOP3000",
                        },
                        "objective": "improve risk adjusted return",
                        "changes": ["revise combo expression"],
                    }
                ),
                encoding="utf-8",
            )
            (candidate_dir / "candidate-1.json").write_text(
                json.dumps(
                    {
                        "candidate_id": "candidate-1",
                        "candidate_ref": "branch-1",
                        "alpha_id": "CANDIDATE",
                        "workflow": "optimization",
                        "status": "RA_UNAVAILABLE",
                        "metrics": {
                            "sharpe": 1.4,
                            "turnover": 0.25,
                            "drawdown": 0.08,
                        },
                        "failures": [],
                        "pending": ["ra_checks_unsettled_or_unavailable"],
                    }
                ),
                encoding="utf-8",
            )
            output = StringIO()
            with patch(
                "alpha_research.cli_commands.status.CandidatePool.build_index",
                return_value={"status": "available", "entries": []},
            ):
                with redirect_stdout(output):
                    self.assertEqual(
                        run_status_command(
                            SimpleNamespace(config=config),
                            root_path,
                            root_path / "state" / "stop.flag",
                        ),
                        0,
                    )
            report = json.loads(output.getvalue())
            branch = report["candidate_branches"][0]
            self.assertEqual(branch["source_metrics"]["sharpe"], 1.0)
            self.assertEqual(branch["candidate_metrics"]["sharpe"], 1.4)
            self.assertAlmostEqual(branch["metric_deltas"]["sharpe"], 0.4)
            self.assertAlmostEqual(branch["metric_deltas"]["turnover"], 0.05)
            self.assertAlmostEqual(branch["metric_deltas"]["drawdown"], -0.02)
            self.assertEqual(
                branch["candidate_pending"], ["ra_checks_unsettled_or_unavailable"]
            )

    def test_status_exposes_canonical_application_owned_policy(self):
        with TemporaryDirectory() as root:
            config = Path(root) / "config" / "nastu_quant.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps({"scope": {"region": "USA"}}), encoding="utf-8"
            )
            output = StringIO()
            args = SimpleNamespace(config=config)
            with (
                patch(
                    "alpha_research.cli_commands.status.CandidatePool.build_index",
                    return_value={"status": "available", "entries": []},
                ),
                redirect_stdout(output),
            ):
                self.assertEqual(
                    run_status_command(
                        args, Path(root), Path(root) / "state" / "stop.flag"
                    ),
                    0,
                )
            report = json.loads(output.getvalue())
            policy = report["qualification_policy"]
            self.assertEqual(policy["status"], "available")
            self.assertEqual(policy["candidate"], DEFAULT_CONFIG["gate"])
            self.assertEqual(policy["preferred"], DEFAULT_CONFIG["preferred"])
            self.assertEqual(policy["policy_sha256"], policy_hash(DEFAULT_CONFIG))

    def test_status_projects_super_scope_eligibility_and_unresolved_evidence(self):
        with TemporaryDirectory() as root:
            root_path = Path(root)
            config = root_path / "config" / "nastu_quant.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps({"scope": {"region": "USA"}}), encoding="utf-8"
            )
            state = root_path / "state" / "research_v1_1"
            records = state / "super_run"
            snapshots = state / "super_runs"
            records.mkdir(parents=True)
            snapshots.mkdir(parents=True)
            run_id = "a" * 32
            snapshot = snapshots / f"{run_id}.json"
            snapshot.write_text(
                json.dumps(
                    {
                        "run_id": run_id,
                        "region": "USA",
                        "objective": "selection quality",
                        "requested_delay": 1,
                        "allowed_delays": [1, 2],
                        "active_submitted_pool": [
                            {"alpha_id": "A1"},
                            {"alpha_id": "A2"},
                        ],
                        "unresolved": [{"reason": "settings_unreadable"}],
                        "platform_super_schema": {
                            "selectionLimit": {"type": "integer"}
                        },
                    }
                ),
                encoding="utf-8",
            )
            batch_id = "20261127_120000_abcd1234"
            (snapshots / f"{run_id}_{batch_id}_prereg.json").write_text(
                json.dumps(
                    {
                        "proposal": {
                            "selection": "rank(signal_a)",
                            "combo": "rank(signal_b)",
                            "hypothesis": "test selection",
                            "rationale": "quality signal",
                            "failure_criterion": "sharpe below target",
                            "settings": {"region": "USA", "delay": 1},
                        },
                        "validation": {"status": "PASS"},
                    }
                ),
                encoding="utf-8",
            )
            (records / f"{run_id}.json").write_text(
                json.dumps(
                    {
                        "run_id": run_id,
                        "batch_id": batch_id,
                        "workflow": "super",
                        "region": "USA",
                        "objective": "selection quality",
                        "status": "candidate_evaluated",
                        "platform_record_ref": str(snapshot),
                        "simulation_intent_ref": str(root_path / "intent.json"),
                        "candidate_alpha_id": "C1",
                        "candidate_status": "CANDIDATE",
                        "preferred_status": "NOT_PREFERRED",
                        "updated_at": "2026-11-27T10:00:00+00:00",
                    }
                ),
                encoding="utf-8",
            )
            (records / "malformed.json").write_text("[]", encoding="utf-8")
            output = StringIO()
            with patch(
                "alpha_research.cli_commands.status.CandidatePool.build_index",
                return_value={"status": "available", "entries": []},
            ):
                with redirect_stdout(output):
                    self.assertEqual(
                        run_status_command(
                            SimpleNamespace(config=config),
                            root_path,
                            root_path / "state" / "stop.flag",
                        ),
                        0,
                    )
            report = json.loads(output.getvalue())
            run = next(
                row for row in report["super_runs"] if row.get("run_id") == run_id
            )
            self.assertEqual(run["region"], "USA")
            self.assertEqual(run["requested_delay"], 1)
            self.assertEqual(run["allowed_delays"], [1, 2])
            self.assertEqual(run["eligible_alpha_count"], 2)
            self.assertEqual(run["unresolved_count"], 1)
            self.assertEqual(run["selection"], "rank(signal_a)")
            self.assertEqual(run["combo"], "rank(signal_b)")
            self.assertEqual(run["settings"]["delay"], 1)
            self.assertEqual(run["validation"]["status"], "PASS")
            self.assertEqual(run["candidate_alpha_id"], "C1")
            self.assertEqual(
                run["simulation_intent_ref"], str(root_path / "intent.json")
            )
            self.assertTrue(
                any(row.get("status") == "unreadable" for row in report["super_runs"])
            )


class WorkbenchRecordStoreTests(unittest.TestCase):
    def test_project_records_round_trip_through_locked_store(self):
        with TemporaryDirectory() as root:
            payload = {
                "version": 1,
                "cases": [
                    {
                        "id": "case-1",
                        "name": "USA Regular",
                        "workflow": "regular",
                        "region": "USA",
                        "phase": "scope",
                        "ppa": False,
                    }
                ],
                "alphas": [
                    {
                        "id": "alpha-1",
                        "caseId": "case-1",
                        "name": "Analyst Alpha",
                        "metrics": {},
                    }
                ],
            }
            result = save_workbench_records(root, payload)
            self.assertEqual(
                result,
                {
                    "saved": True,
                    "case_count": 1,
                    "alpha_count": 1,
                },
            )
            self.assertEqual(load_workbench_records(root), payload)

    def test_project_records_reject_stale_revision(self):
        with TemporaryDirectory() as root:
            original = load_workbench_records(root)
            revision = workbench_revision(original)
            first = {
                "version": 1,
                "cases": [
                    {
                        "id": "first",
                        "name": "First",
                        "workflow": "regular",
                        "region": "USA",
                        "phase": "scope",
                    }
                ],
                "alphas": [],
            }
            second = {
                "version": 1,
                "cases": [
                    {
                        "id": "second",
                        "name": "Second",
                        "workflow": "regular",
                        "region": "USA",
                        "phase": "scope",
                    }
                ],
                "alphas": [],
            }
            save_workbench_records(root, first, expected_revision=revision)
            with self.assertRaises(WorkbenchRecordConflict):
                save_workbench_records(root, second, expected_revision=revision)
            self.assertEqual(load_workbench_records(root), first)
            save_workbench_records(
                root, second, expected_revision=workbench_revision(first)
            )
            self.assertEqual(load_workbench_records(root), second)

    def test_records_http_contract_rejects_missing_and_stale_preconditions(self):
        with TemporaryDirectory() as root:
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            port = server.server_address[1]
            server.RequestHandlerClass = handler_for(["--state-root", root], port)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            origin = f"http://127.0.0.1:{port}"

            def call(method, payload=None, revision=None):
                headers = {"Origin": origin, "Content-Type": "application/json"}
                if revision is not None:
                    headers["If-Match"] = revision
                with closing(
                    http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                ) as conn:
                    conn.request(
                        method,
                        "/api/workbench-records",
                        json.dumps(payload) if payload is not None else None,
                        headers,
                    )
                    response = conn.getresponse()
                    return (
                        response.status,
                        response.getheader("ETag"),
                        json.loads(response.read()),
                    )

            status, revision, original = call("GET")
            self.assertEqual(status, 200)
            self.assertEqual(revision, workbench_revision(original))
            first = {
                "version": 1,
                "cases": [
                    {
                        "id": "first",
                        "name": "First",
                        "workflow": "regular",
                        "region": "USA",
                        "phase": "scope",
                    }
                ],
                "alphas": [],
            }
            self.assertEqual(call("POST", first)[0], 428)
            status, next_revision, _ = call("POST", first, revision)
            self.assertEqual(status, 200)
            self.assertEqual(next_revision, workbench_revision(first))
            self.assertEqual(call("POST", original, revision)[0], 412)
            self.assertEqual(call("GET")[2], first)

    def test_project_records_reject_duplicate_ids_and_non_finite_values(self):
        valid_case = {
            "id": "same",
            "name": "USA Regular",
            "workflow": "regular",
            "region": "USA",
            "phase": "scope",
            "ppa": False,
        }
        duplicate = {
            "version": 1,
            "cases": [valid_case, dict(valid_case)],
            "alphas": [],
        }
        non_finite = {
            "version": 1,
            "cases": [
                {
                    "id": "case-1",
                    "name": "USA Regular",
                    "workflow": "regular",
                    "region": "USA",
                    "phase": "scope",
                    "metric": float("nan"),
                }
            ],
            "alphas": [],
        }
        with self.assertRaisesRegex(ValueError, "重复"):
            _validate_workbench_records(duplicate)
        with self.assertRaisesRegex(ValueError, "无法保存"):
            _validate_workbench_records(non_finite)


class WorkbenchFieldPrestudyAdmissionTests(unittest.TestCase):
    def test_prestudy_without_budget_derives_full_template_limit(self):
        started = []
        application = SimpleNamespace(start=lambda *args, **kwargs: started.append(args) or {
            "task_id": "a" * 32, "workflow": "regular", "status": "queued"})
        workspace = SimpleNamespace(open=lambda supplied: application,
                                    arguments=(), root=Path("/tmp/state"))
        request = {"region": "USA", "delay": 1, "universe": "TOP3000",
                   "dataset_id": "analyst10", "field_offset": 0, "field_count": 20,
                   "allow_brain_simulation": True, "operation_id": "a" * 32}
        status, _ = WorkbenchCommands(workspace).execute("/api/field-prestudy", request, None)
        self.assertEqual(status, 202)
        command = started[0][1]
        self.assertEqual(command[command.index("--max-simulations") + 1], "240")

    def test_workbench_admits_only_bounded_model_free_field_prestudy(self):
        started = []
        application = SimpleNamespace(start=lambda *args, **kwargs: started.append((args, kwargs)) or {
            "task_id": "a" * 32, "workflow": "regular", "status": "queued"})
        credentials = {"username": "reader", "password": "not-retained"}
        workspace = SimpleNamespace(open=lambda supplied: application,
                                    arguments=("--state-root", "/tmp/state"),
                                    root=Path("/tmp/state"))
        commands = WorkbenchCommands(workspace)
        request = {"region": "USA", "delay": 1, "universe": "TOP3000",
            "dataset_id": "analyst10", "field_offset": 0, "field_count": 20,
            "max_simulations": 24, "allow_brain_simulation": True,
            "operation_id": "a" * 32}
        status, result = commands.execute("/api/field-prestudy", request, credentials)
        self.assertEqual(status, 202)
        self.assertEqual(result["status"], "queued")
        args, kwargs = started[0]
        self.assertEqual(args[0], "regular")
        self.assertEqual(args[2], None)
        self.assertEqual(args[3], 1)
        self.assertEqual(kwargs["operation_id"], "a" * 32)
        self.assertIn("prestudy-fields", args[1])
        self.assertIn("--allow-brain-simulation", args[1])
        self.assertNotIn("--lead", args[1])
        self.assertNotIn("--executor", args[1])

    def test_single_dataset_prestudy_binds_shared_slot_count(self):
        from unittest.mock import Mock
        from workbench.application.commands import WorkbenchCommands
        app = Mock()
        commands = WorkbenchCommands(SimpleNamespace(open=lambda _: app))
        request = {"region": "USA", "delay": 1, "universe": "TOP3000", "dataset_id": "analyst10",
                   "field_offset": 0, "field_count": 20, "simulation_slots": 4,
                   "allow_brain_simulation": True, "operation_id": "b" * 32}
        commands.execute("/api/field-prestudy", request, None)
        workflow, arguments, models, slots = app.start.call_args.args
        self.assertEqual((workflow, models, slots), ("regular", None, 4))
        self.assertEqual(build_parser().parse_args(arguments).simulation_slots, 4)
        for bad in (False, 0, 9):
            with self.assertRaises(ValueError):
                commands.execute("/api/field-prestudy", {**request, "simulation_slots": bad}, None)
        self.assertEqual(app.start.call_count, 1)

    def test_workbench_rejects_implicit_or_unbounded_prestudy(self):
        application = SimpleNamespace(start=lambda *args, **kwargs: self.fail("must not start"))
        workspace = SimpleNamespace(open=lambda supplied: application,
                                    arguments=(), root=Path("/tmp/state"))
        commands = WorkbenchCommands(workspace)
        valid = {"region": "USA", "delay": 1, "universe": "TOP3000",
            "dataset_id": "analyst10", "field_offset": 0, "field_count": 20,
            "max_simulations": 24, "allow_brain_simulation": True,
            "operation_id": "a" * 32}
        invalid = []
        for key, value in (("allow_brain_simulation", False), ("field_offset", -1),
                           ("field_count", 101), ("max_simulations", 1201),
                           ("delay", True), ("operation_id", "../outside")):
            invalid.append({**valid, key: value})
        invalid.append({**valid, "unexpected": True})
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(ValueError):
                commands.execute("/api/field-prestudy", request, None)

    def test_prestudy_request_resolves_without_model_roles(self):
        with TemporaryDirectory() as root:
            config = dict(DEFAULT_CONFIG)
            config["scope"] = {}
            args = SimpleNamespace(command="prestudy-fields", allow_brain_simulation=True,
                max_simulations=24, field_offset=0, field_count=20,
                region="USA", delay=1, universe="TOP3000", dataset="analyst10", category=None)
            resolved = ResearchRequestResolver(root, config).resolve(args)
            self.assertFalse(resolved.needs_model)
            self.assertEqual(resolved.request.mode, "field_prestudy")
            self.assertEqual(resolved.request.dataset_ids, ("analyst10",))
            self.assertEqual(resolved.request.prestudy_count, 20)
            args.max_simulations = None
            self.assertEqual(ResearchRequestResolver(root, config).resolve(args).request.max_simulations, 240)


    def test_cli_requires_explicit_simulation_authorization_for_prestudy(self):
        parser = build_parser()
        command = ["prestudy-fields", "--region", "USA", "--dataset", "analyst10",
            "--delay", "1", "--universe", "TOP3000", "--field-count", "20",
            "--max-simulations", "24"]
        with self.assertRaises(SystemExit):
            parser.parse_args(command)
        args = parser.parse_args(command + ["--allow-brain-simulation"])
        self.assertEqual(args.command, "prestudy-fields")
        self.assertEqual(args.simulation_slots, 1)
        self.assertTrue(args.allow_brain_simulation)
        self.assertIsNone(args.lead)
        self.assertIsNone(args.executor)


class WorkbenchDataProfilesEndpointTests(unittest.TestCase):
    credentials = {"username": "offline@example.invalid", "password": "offline-secret"}

    @contextmanager
    def profile_server(self, root, *, credentials_from_config=False):
        server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        port = server.server_address[1]
        handler = handler_for(
            ["--state-root", root], port,
            credentials_from_config=credentials_from_config,
        )
        server.RequestHandlerClass = handler
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def call(method, path, payload=None, cookie=None):
            headers = {"Origin": f"http://127.0.0.1:{port}",
                       "Content-Type": "application/json"}
            if cookie is not None:
                headers["Cookie"] = cookie
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as conn:
                conn.request(method, path, json.dumps(payload) if payload is not None else None,
                             headers)
                response = conn.getresponse()
                return response.status, response.getheader("Set-Cookie"), json.loads(response.read())

        try:
            yield handler, call
        finally:
            server.shutdown()
            handler.workspace_resources.close()
            server.server_close()
            thread.join(timeout=3)

    def test_local_diagnostic_fill_authorization_preview_and_command(self):
        from urllib.parse import urlencode
        from unittest.mock import Mock
        from tests.portable_temp import TemporaryDirectory as PortableDirectory
        from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
        from alpha_research.application.queries.data_profiles import DataProfiles
        from alpha_research.knowledge.field_profiles import FieldProfileRepository, catalog_profile
        from alpha_research.state.project_layout import ProjectLayout

        scope = {"region": "GBR", "delay": 1, "universe": "TOP700"}
        field = {"id": "field_x", "type": "VECTOR", "description": "Synthetic measurement",
                 "coverage": 0.0, "dateCoverage": 1.0, "dataset": {"id": "d1"}}
        with (
            PortableDirectory() as root,
            patch.object(ProjectLayout, "catalog_root", return_value=Path(root) / "knowledge"),
            workbench_runtime(),
            self.profile_server(root) as (handler, call),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline only")) as network,
        ):
            status, headers, _ = call("POST", "/api/credentials", self.credentials)
            self.assertEqual(status, 200)
            cookie = headers.split(";", 1)[0]
            workspace = handler.workspace_resources
            runtime = workspace.account
            query = CatalogQuery.create("get_datafields", {**scope, "dataset_id": "d1"}, runtime.client.base_url)
            with runtime.snapshots.lease():
                runtime.snapshots.save(query, [field])
            runtime.identity.namespace()  # A previous probe has already provisioned this account.
            reader = DataProfiles(runtime)
            repo = FieldProfileRepository(reader.profile_root, account_namespace=reader.profile_account,
                                          dataset_id="d1", scope=scope)
            profile = catalog_profile(field)
            def add(name, parameter):
                profile["diagnostics"][name].setdefault("observations", []).append({
                    "parameter": parameter, "status": "PARTIAL", "adapter": "vec_avg",
                    "counts": {"long_count": 10, "short_count": 0}})
            add("nonzero_ratio", "nonzero")
            add("update_cadence", 5)
            repo.get_or_create(field, profile=profile)
            base = "/api/data-profiles?"
            status, _, report = call("GET", base + urlencode(dict(scope, kind="fields", dataset_id="d1")), cookie=cookie)
            self.assertEqual(status, 200, report)
            progress = report["items"][0]["diagnostic_progress"]
            target = {**scope, "dataset_id": "d1", "field_id": "field_x",
                      "target_sha256": progress["target_sha256"],
                      "requested": ",".join(item["key"] for item in progress["missing"])}
            preview = base + urlencode(dict(target, kind="diagnostic_gaps"))
            status, _, plan = call("GET", preview, cookie=cookie)
            self.assertEqual(status, 200, plan)
            self.assertEqual(len(plan["missing"]), 9)
            request = dict(target, mode="fill_missing", allow_brain_simulation=True,
                           operation_id=plan["operation_id"], plan_sha256=plan["plan_sha256"])
            start = Mock(return_value={"task_id": plan["operation_id"], "status": "queued"})
            with patch.object(workspace.application, "start", start):
                def post(**changes):
                    return call("POST", "/api/field-prestudy", {**request, **changes}, cookie)
                self.assertEqual(post(allow_brain_simulation=False)[0], 400)
                self.assertEqual(post(delay=0)[0], 400)
                self.assertEqual(post(max_simulations=12)[0], 400)
                self.assertEqual(post(target_sha256="b"*64)[0], 409)
                self.assertEqual(post(plan_sha256="c"*64)[0], 409)
                start.assert_not_called()
                status, _, result = post()
                self.assertEqual(status, 202, result)
                self.assertEqual(result["max_simulations"], 9)
                original = start.call_args
                args = original.args[1]
                self.assertEqual((original.args[0], original.args[2:]), ("regular", (None, 1)))
                resolved = ResearchRequestResolver(root, {"scope": {}}).resolve(build_parser().parse_args(args))
                self.assertFalse(resolved.needs_model)
                self.assertEqual(resolved.request.max_simulations, 9)
                self.assertEqual(set(resolved.request.missing_probes), set(target["requested"].split(",")))
                self.assertEqual(post()[0], 202)
                self.assertEqual(start.call_args, original)
                add("update_cadence", 21)
                repo.get_or_create(field, profile=profile)
                self.assertEqual(post()[0], 409)
                self.assertEqual(start.call_count, 2)
                self.assertEqual(len(call("GET", preview, cookie=cookie)[2]["missing"]), 8)
            network.assert_not_called()

    def test_profile_plan_shared_cli_http_and_local_family_evidence(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from tests.portable_temp import TemporaryDirectory as PortableDirectory
        from tests.test_profile_build_contracts import field, payload, SCOPE, Journal
        from alpha_research.cli import main
        from alpha_research.application.profile_build import ProfileBuilder
        from alpha_research.application.profile_build_state import ProfileBuildState, ProfilePlanStore
        from alpha_research.integrations.brain.client import BrainHttpClient
        from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
        from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
        from alpha_research.state.project_layout import ProjectLayout

        with (
            PortableDirectory() as tmp,
            patch.object(ProjectLayout, "catalog_root", return_value=Path(tmp) / "knowledge"),
            workbench_runtime(),
            self.profile_server(tmp) as (handler, call),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline only")) as network,
            patch.object(BrainHttpClient, "configured_account", return_value=self.credentials["username"]),
        ):
            root = Path(tmp)
            status, headers, _ = call("POST", "/api/credentials", self.credentials)
            self.assertEqual(status, 200)
            cookie = headers.split(";", 1)[0]
            account = handler.workspace_resources.account
            for name, members in (("get_datasets", [{"id": "d1", "description": "earnings estimates"}]),
                                  ("get_datafields", [field(1), field(2)])):
                query = CatalogQuery.create(name, {**SCOPE, "dataset_id": "d1"}, account.client.base_url)
                with account.snapshots.lease():
                    account.snapshots.save(query, members)
            local = account.local_profile_catalog()
            sha = local.current(SCOPE)["snapshot_sha256"]
            req = payload()
            prepare = {**SCOPE, "kind": "profile_scope", "snapshot_sha256": sha, "target": req["target"]}
            status, _, result = call("POST", "/api/catalog/pull", prepare, cookie)
            self.assertEqual(status, 200, result)
            self.assertEqual(result["status"], "RETAINED")
            status, _, preview = call("POST", "/api/intelligence/profile-plans", req, cookie)
            self.assertEqual(status, 200, preview)
            self.assertEqual(preview["status"], "READY")
            self.assertNotIn("offline-secret", json.dumps(preview))
            request_file = root / "request.json"
            request_file.write_text(json.dumps(req), encoding="utf-8")
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["--state-root", tmp, "cognition-profile-plan", "--request", str(request_file)]), 0)
            self.assertEqual(json.loads(out.getvalue()), preview)
            self.assertEqual(call("POST", "/api/intelligence/profile-plans", {**req, "maximum": 1}, cookie)[0], 409)
            self.assertEqual(call("POST", "/api/intelligence/profile-plans", {**req, "refresh": True}, cookie)[0], 400)
            plan = ProfilePlanStore(root).load(preview["plan_id"], preview["plan_sha256"])
            repo, journal = IntelligenceRepository(account.snapshot_root), Journal()
            ProfileBuilder(ProfileBuildState(root / "worker"), repo, repo, decisions=journal.port,
                           usage=journal.usage, check_stop=lambda: None).run(
                plan, {k: local.read_verified_catalog(v) for k, v in plan["sources"].items()})
            base = "/api/data-profiles/structure?region=USA&delay=1&universe=TOP3000&kind="
            status, _, data = call("GET", base + "dataset_profile&dataset_id=d1", cookie=cookie)
            self.assertEqual(status, 200, data)
            self.assertEqual(data["individual_dataset_semantics"]["status"], "PROPOSED")
            status, _, fields = call("GET", "/api/data-profiles?region=USA&delay=1&universe=TOP3000&kind=fields&dataset_id=d1", cookie=cookie)
            self.assertEqual(status, 200, fields)
            family = fields["items"][0]["family_refs"][0]
            url = base + "family_members&dataset_id=d1&family_id=" + family["family_id"]
            self.assertEqual(call("GET", url, cookie=cookie)[0], 409)
            status, _, page = call("GET", url + "&page=2&page_size=1&taxonomy_sha256=" + family["taxonomy_sha256"], cookie=cookie)
            self.assertEqual(status, 200, page)
            self.assertEqual(page["items"][0]["id"], "f002")
            history = "/api/intelligence/history?region=USA&delay=1&universe=TOP3000&dataset_id=d1&kind=field_semantics&entity_id=f001"
            status, _, records = call("GET", history, cookie=cookie)
            self.assertEqual(status, 200, records)
            self.assertEqual(records["total"], 1)
            status, _, detail = call("GET", history + "&sha256=" + records["current"], cookie=cookie)
            self.assertEqual(status, 200, detail)
            self.assertEqual(detail["record"]["body"]["entity_id"], "f001")
            network.assert_not_called()

    def test_dataset_structure_refresh_pins_one_directory_and_rejects_a_racing_change(self):
        from alpha_research.integrations.brain.platform_catalog import PlatformCatalog
        from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
        from alpha_research.state.project_layout import ProjectLayout
        from tests.portable_temp import TemporaryDirectory as PortableDirectory

        path = "/api/data-profiles/structure?kind=dataset&region=USA&delay=1&universe=TOP3000&dataset_id=d1"
        choices = {"instrument_options": [{"InstrumentType": "EQUITY", "Region": "USA",
                                            "Delay": 1, "Universe": ["TOP3000"]}]}
        native = [{"id": "d1", "name": "Fixture"}]
        fields = [{"id": "field1", "type": "MATRIX", "dataset": {"id": "d1"}}]
        with (
            PortableDirectory() as root,
            patch.object(ProjectLayout, "catalog_root", return_value=Path(root) / "knowledge"),
            workbench_runtime(),
            self.profile_server(root) as (handler, call),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline only")) as network,
        ):
            status, headers, _ = call("POST", "/api/credentials", self.credentials)
            self.assertEqual(status, 200)
            cookie = headers.split(";", 1)[0]
            account = handler.workspace_resources.account

            def publish_snapshot(command, params):
                query = CatalogQuery.create(command, params, account.client.base_url)
                rows = {"get_datasets": native, "get_datafields": fields}[command]
                with account.snapshots.lease():
                    account.snapshots.save(query, rows)
                return rows

            with (patch.object(account.catalog, "setting_options", return_value=choices),
                  patch.object(account.catalog_maintenance, "pull", side_effect=publish_snapshot) as pull):
                status, _, result = call("GET", path + "&refresh=1", cookie=cookie)
                self.assertEqual(status, 200, result)
                self.assertEqual(result["scanned_field_count"], 1)
                self.assertEqual([c.args[0] for c in pull.call_args_list], ["get_datasets", "get_datafields"])
                pull.reset_mock()
                self.assertEqual(call("GET", path, cookie=cookie)[0], 200)
                old = {"complete": True, "datasets": native, "categories": [], "snapshot_sha256": "f" * 64}
                with patch.object(PlatformCatalog, "datasets", return_value=old):
                    self.assertEqual(call("GET", path, cookie=cookie)[0], 409)
                pull.assert_not_called()
            network.assert_not_called()

    def test_scope_classification_over_http_pins_directory_and_pages_without_network(self):
        from tests.portable_temp import TemporaryDirectory as PortableDirectory
        from alpha_research.integrations.brain.platform_catalog import PlatformCatalog
        from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
        from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
        from alpha_research.knowledge.taxonomy_publication import ScopeDatasetTaxonomyPublication
        from alpha_research.state.project_layout import ProjectLayout

        scope = {"region": "USA", "delay": 1, "universe": "TOP3000"}
        rows = [{"id": "z_unknown", "category": "other"},
                {"id": "eps_revision", "category": {"id": "analyst", "name": "Analyst"}},
                {"id": "eps_mean", "name": "Mean"}]
        rules = [{"id": token, "axis": "information", "label": label, "attribute": "id",
                  "matcher": "token", "value": token, "source_ref": "fixture", "source_sha256": "a" * 64}
                 for token, label in (("eps", "Estimates"), ("revision", "Change"))]
        base = "/api/data-profiles/structure?region=USA&delay=1&universe=TOP3000&kind="
        with (
            PortableDirectory() as root,
            patch.object(ProjectLayout, "catalog_root", return_value=Path(root) / "knowledge"),
            workbench_runtime(),
            self.profile_server(root) as (handler, call),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline only")) as network,
        ):
            status, headers, _ = call("POST", "/api/credentials", self.credentials)
            self.assertEqual(status, 200)
            cookie = headers.split(";", 1)[0]
            account = handler.workspace_resources.account
            query = CatalogQuery.create("get_datasets", scope, account.client.base_url)
            with account.snapshots.lease():
                account.snapshots.save(query, rows)
            choices = {"instrument_options": [{"InstrumentType": "EQUITY", "Region": "USA",
                                                "Delay": 1, "Universe": ["TOP3000"]}]}
            with patch.object(account.catalog, "setting_options", return_value=choices):
                status, _, result = call("GET", base + "categories", cookie=cookie)
            self.assertEqual(status, 200, result)
            self.assertEqual(result["scope_dataset_taxonomy"]["status"], "NOT_FOUND")
            publication = ScopeDatasetTaxonomyPublication(
                PlatformCatalog(account), IntelligenceRepository(account.snapshot_root))
            saved = publication.publish(**scope, rules=rules, exclusive_axes=["information"], producer="fixture")
            with patch.object(account.catalog_maintenance, "pull", return_value=rows) as pull:
                status, _, result = call("GET", base + "categories&refresh=1&page_size=1", cookie=cookie)
            pull.assert_called_once_with("get_datasets", scope)
            self.assertEqual(status, 200, result)
            self.assertEqual(result["unique_dataset_count"], 3)
            self.assertEqual(result["uncategorized_count"], 1)
            self.assertEqual(len(result["items"]), 1)
            summary = result["scope_dataset_taxonomy"]
            self.assertEqual(summary["status"], "PROPOSED")
            self.assertEqual(summary["sha256"], saved["sha256"])
            self.assertEqual(summary["coverage"], {"classified": 2, "total": 3,
                                                   "unclassified": 1, "conflicting": 1})
            self.assertNotIn("dataset_members", summary)
            self.assertNotIn("account_namespace", json.dumps(result))
            self.assertIsNone(summary["sample_count"])
            status, _, selected = call("GET", base + "categories&category=analyst", cookie=cookie)
            self.assertEqual(status, 200, selected)
            self.assertEqual(selected["view"], "category_members")
            self.assertIsNone(selected["scope_dataset_taxonomy"])
            self.assertEqual(selected["items"][0]["datasets"][0]["id"], "eps_revision")
            members = (base + "scope_members&catalog_sha256=" + summary["catalog_sha256"]
                       + "&taxonomy_sha256=" + summary["sha256"] + "&page_size=1")
            status, _, first = call("GET", members + "&q=ESTIMATES", cookie=cookie)
            self.assertEqual(status, 200, first)
            self.assertEqual(first["total"], 2)
            self.assertEqual(first["items"][0]["id"], "eps_mean")
            next_page = members + "&q=ESTIMATES&page=2&version=" + first["version"]
            status, _, second = call("GET", next_page, cookie=cookie)
            self.assertEqual(status, 200, second)
            self.assertEqual(second["items"][0]["id"], "eps_revision")
            self.assertEqual(second["items"][0]["conflicting_axes"], ["information"])
            for key, expected in (("conflict", "eps_revision"), ("uncategorized", "eps_mean"),
                                  ("unclassified", "z_unknown")):
                status, _, filtered = call("GET", members + "&filter=" + key, cookie=cookie)
                self.assertEqual(status, 200, filtered)
                self.assertEqual(filtered["total"], 1)
                self.assertEqual(filtered["items"][0]["id"], expected)
            for path, code in ((members + "&page=2", 409), (next_page + "&filter=conflict", 409),
                               (members + "&refresh=1", 400), (members + "&filter=hidden", 400),
                               (members.replace("delay=1", "delay=2"), 400),
                               (members.replace("USA", "EUR"), 409)):
                self.assertEqual(call("GET", path, cookie=cookie)[0], code)
            publication.publish(**scope, rules=[], producer="fixture", expected=saved["sha256"])
            self.assertEqual(call("GET", next_page, cookie=cookie)[0], 409)
            with account.snapshots.lease():
                account.snapshots.save(query, [{**item, "name": "Renamed"} for item in rows])
            status, _, changed = call("GET", base + "categories", cookie=cookie)
            self.assertEqual(status, 200, changed)
            self.assertEqual(changed["scope_dataset_taxonomy"]["status"], "STALE")
            self.assertIsNone(changed["scope_dataset_taxonomy"]["coverage"])
            self.assertEqual(changed["unique_dataset_count"], 3)
            self.assertEqual(call("GET", members, cookie=cookie)[0], 409)
            network.assert_not_called()

    def test_first_profile_request_uses_local_read_only_account_context(self):
        from alpha_research.integrations.brain.client import BrainHttpClient

        with TemporaryDirectory() as root:
            credentials_path = Path(root) / "credentials.json"
            credentials_path.write_text(json.dumps({
                "email": self.credentials["username"],
                "password": self.credentials["password"],
            }), encoding="utf-8")
            snapshot_root = Path(root) / "knowledge"
            client = BrainHttpClient()
            self.addCleanup(client.close)
            with (
                patch.dict(os.environ, {"BRAIN_CREDENTIALS_FILE": str(credentials_path)}),
                patch("alpha_research.state.paths.CATALOG_SNAPSHOT_ROOT", snapshot_root),
                self.profile_server(root, credentials_from_config=True) as (handler, call),
                patch.object(http_handler.WorkbenchWorkspace, "open",
                             side_effect=AssertionError("profile read must not start BRAIN runtime")) as open_runtime,
                patch("alpha_research.integrations.brain.client.BrainHttpClient",
                      return_value=client) as client_factory,
                patch("requests.sessions.Session.request",
                      side_effect=AssertionError("profile read must not use network")) as network,
            ):
                workspace = handler.workspace_resources
                self.assertIsNone(workspace.account)
                status, _, payload = call("GET", "/api/data-profiles?kind=scopes")
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["source"], "LOCAL_CACHE_ONLY")
                self.assertEqual(payload["items"], [])
                self.assertIsNone(workspace.account)
                self.assertIsNone(workspace.application)
                open_runtime.assert_not_called()
                network.assert_not_called()
                client_factory.assert_called_once_with(credentials=None)
                self.assertEqual(client.catalog_account, self.credentials["username"])
                self.assertTrue(client._closed)
                self.assertFalse(client.authenticated)
                self.assertFalse((snapshot_root / ".catalog-snapshot-key").exists())
                self.assertFalse((Path(root) / "state" / "platform" / ".catalog-snapshot-key").exists())

    def test_profile_request_reuses_bound_runtime_without_network(self):
        with (
            TemporaryDirectory() as root,
            workbench_runtime() as credentials_used,
            self.profile_server(root) as (handler, call),
            patch("requests.sessions.Session.request",
                  side_effect=AssertionError("offline profile fixture must not use network")) as network,
        ):
            status, cookie_header, payload = call("POST", "/api/credentials", self.credentials)
            self.assertEqual(status, 200, payload)
            cookie = cookie_header.split(";", 1)[0]
            workspace = handler.workspace_resources
            account = workspace.account
            self.assertIsNotNone(account)
            self.assertEqual(credentials_used, [(self.credentials["username"], self.credentials["password"])])
            with (
                patch.object(http_handler.WorkbenchWorkspace, "open",
                             side_effect=AssertionError("profile read must not reopen runtime")) as open_runtime,
                patch("alpha_research.integrations.brain.client.BrainHttpClient",
                      side_effect=AssertionError("bound profile read must reuse account")) as client_factory,
            ):
                status, _, payload = call("GET", "/api/data-profiles?kind=scopes", cookie=cookie)
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["source"], "LOCAL_CACHE_ONLY")
                self.assertIs(workspace.account, account)
                self.assertFalse(account.client._closed)
                open_runtime.assert_not_called()
                client_factory.assert_not_called()
                network.assert_not_called()

    def test_profile_request_rejects_browser_account_mismatch(self):
        with (
            TemporaryDirectory() as root,
            workbench_runtime(),
            self.profile_server(root) as (handler, call),
            patch("requests.sessions.Session.request",
                  side_effect=AssertionError("offline profile fixture must not use network")) as network,
        ):
            status, cookie_header, payload = call("POST", "/api/credentials", self.credentials)
            self.assertEqual(status, 200, payload)
            cookie = cookie_header.split(";", 1)[0]
            workspace = handler.workspace_resources
            account = workspace.account
            self.assertIsNotNone(account)
            # Simulate a stale browser identity at the credential-resolution boundary.
            # A normal credential POST itself rejects switching the bound account.
            with (
                patch.object(handler, "browser_credentials",
                             return_value={**self.credentials, "username": "other@example.invalid"}),
                patch.object(http_handler.WorkbenchWorkspace, "open",
                             side_effect=AssertionError("mismatch must not reopen runtime")) as open_runtime,
                patch("alpha_research.integrations.brain.client.BrainHttpClient",
                      side_effect=AssertionError("mismatch must not create a client")) as client_factory,
                patch("alpha_research.application.queries.data_profiles.DataProfiles.query",
                      side_effect=AssertionError("mismatch must not read account data")) as query,
            ):
                status, _, payload = call("GET", "/api/data-profiles?kind=scopes", cookie=cookie)
                self.assertEqual(status, 403, payload)
                self.assertIs(workspace.account, account)
                open_runtime.assert_not_called()
                client_factory.assert_not_called()
                query.assert_not_called()
                network.assert_not_called()


class WorkbenchPlanEndpointTests(unittest.TestCase):
    def test_read_only_preflight_does_not_require_model_roles(self):
        entered = threading.Event()
        commands = []
        child_credentials = []

        def run(command, **kwargs):
            commands.append(command)
            child_credentials.append(kwargs.get("input"))
            entered.set()
            return complete_workbench_child(
                command,
                kwargs,
                {
                    "status": "planned",
                    "plan_id": "plan-123",
                    "datasets": [{"combinations": [{}, {}]}],
                    "unresolved": [],
                },
            )

        with (
            TemporaryDirectory() as root,
            patch.object(subprocess, "run", side_effect=run),
            workbench_runtime() as account_credentials,
        ):
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            port = server.server_address[1]
            server.RequestHandlerClass = handler_for(["--state-root", root], port)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{port}"

                def post(path, payload, cookie=""):
                    with closing(
                        http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    ) as connection:
                        connection.request(
                            "POST",
                            path,
                            json.dumps(payload),
                            {
                                "Origin": origin,
                                "Content-Type": "application/json",
                                "Cookie": cookie,
                            },
                        )
                        response = connection.getresponse()
                        body = json.loads(response.read())
                        return response.status, response.getheader("Set-Cookie"), body

                status, cookie_header, _ = post(
                    "/api/credentials",
                    {
                        "username": "offline@example.invalid",
                        "password": "offline-secret",
                    },
                )
                self.assertEqual(status, 200)
                cookie = cookie_header.split(";", 1)[0]
                status, _, launched = post(
                    "/api/plan",
                    {
                        "workflow": "regular",
                        "region": "USA",
                        "dataset_ids": ["analyst10"],
                        "delay": 1,
                    },
                    cookie,
                )
                self.assertEqual(status, 202)
                self.assertTrue(entered.wait(3))

                deadline = time.monotonic() + 3
                report = None
                while time.monotonic() < deadline:
                    with closing(
                        http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    ) as connection:
                        connection.request("GET", "/api/launch")
                        response = connection.getresponse()
                        report = json.loads(response.read())
                    if report["status"] not in {"queued", "running"}:
                        break
                    time.sleep(0.01)

                self.assertEqual(report["status"], "exited")
                self.assertEqual(report["workflow"], "regular_plan")
                self.assertEqual(report["plan_id"], "plan-123")
                self.assertEqual(report["dataset_count"], 1)
                self.assertEqual(report["combination_count"], 2)
                self.assertEqual(child_credentials, [None])
                self.assertEqual(
                    account_credentials, [("offline@example.invalid", "offline-secret")]
                )
                self.assertIn("plan-regular", commands[0])
                self.assertNotIn("--lead", commands[0])
                self.assertNotIn("--executor", commands[0])
                self.assertNotIn("run-campaign", commands[0])
                self.assertEqual(launched["workflow"], "regular_plan")
            finally:
                server.shutdown()
                server.RequestHandlerClass.workspace_resources.close()
                server.server_close()
                thread.join(timeout=3)


class WorkbenchConfiguredCredentialsTests(unittest.TestCase):
    def test_file_mode_delegates_credentials_to_cli_without_browser_password(self):
        with TemporaryDirectory() as root:
            credential_path = Path(root) / "credentials.json"
            credential_path.write_text(
                json.dumps(
                    {"email": "fixture@example.invalid", "password": "fixture-secret"}
                ),
                encoding="utf-8",
            )
            calls = []

            def run(command, **kwargs):
                calls.append((command, kwargs))
                return complete_workbench_child(
                    command, kwargs, {"status": "planned", "plan_id": "fixture-plan"}
                )

            with (
                patch.dict(
                    os.environ, {"BRAIN_CREDENTIALS_FILE": str(credential_path)}
                ),
                patch.object(subprocess, "run", side_effect=run),
                workbench_runtime() as account_credentials,
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
                port = server.server_address[1]
                server.RequestHandlerClass = handler_for(
                    ["--state-root", root], port, credentials_from_config=True
                )
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:

                    def call(method, path, payload=None):
                        with closing(
                            http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        ) as conn:
                            conn.request(
                                method,
                                path,
                                json.dumps(payload) if payload is not None else None,
                                {
                                    "Origin": f"http://127.0.0.1:{port}",
                                    "Content-Type": "application/json",
                                },
                            )
                            response = conn.getresponse()
                            return response.status, json.loads(response.read())

                    status, credentials = call("GET", "/api/credentials")
                    self.assertEqual(status, 200)
                    self.assertEqual(
                        credentials,
                        {
                            "configured": True,
                            "source": "config_file",
                            "authentication_verified": False,
                        },
                    )
                    self.assertEqual(
                        call(
                            "POST",
                            "/api/credentials",
                            {"username": "other", "password": "other"},
                        )[0],
                        409,
                    )
                    status, launch = call(
                        "POST",
                        "/api/plan",
                        {"workflow": "regular", "region": "USA", "delay": 1},
                    )
                    self.assertEqual(status, 202)
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline:
                        _, report = call("GET", "/api/launch")
                        if report["status"] not in {"queued", "running"}:
                            break
                        time.sleep(0.01)
                    self.assertEqual(report["status"], "exited")
                    self.assertEqual(len(calls), 1)
                    command, kwargs = calls[0]
                    self.assertNotIn("--brain-credentials-stdin", command)
                    self.assertNotIn("input", kwargs)
                    self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
                    self.assertNotIn("fixture-secret", json.dumps(report))
                    credential_path.unlink()
                    self.assertFalse(call("GET", "/api/credentials")[1]["configured"])
                    self.assertEqual(
                        call(
                            "POST",
                            "/api/plan",
                            {"workflow": "regular", "region": "USA", "delay": 1},
                        )[0],
                        401,
                    )
                    self.assertEqual(len(calls), 1)
                finally:
                    server.RequestHandlerClass.workspace_resources.close()
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=3)


class WorkbenchLaunchPersistenceTests(unittest.TestCase):
    def test_inflight_launch_is_restored_as_unknown_and_blocks_replay(self):
        with TemporaryDirectory() as root:
            log_dir = Path(root) / "state" / "logs" / "workbench"
            launch_id = "a" * 32
            LaunchRepository(log_dir).save(
                launch_id,
                {
                    "workflow": "super",
                    "status": "running",
                    "started_at": "2026-11-27T10:00:00+00:00",
                    "args": ["run-super"],
                    "models": None,
                },
            )

            restored = LaunchRepository(log_dir).current()

            self.assertEqual(restored["launch_id"], launch_id)
            self.assertEqual(restored["status"], "execution_unknown")
            self.assertTrue(restored["recovery_required"])
            self.assertEqual(restored["process_state"], "START_NOT_PROVEN")
            persisted = json.loads(
                (log_dir / f"{launch_id}.launch.json").read_text(encoding="utf-8")
            )
            self.assertEqual(persisted["status"], "running")
            self.assertEqual(
                LaunchRepository(log_dir).history()[0]["launch_id"], launch_id
            )

    def test_legacy_terminal_progress_is_not_misclassified_as_running(self):
        with TemporaryDirectory() as root:
            log_dir = Path(root) / "state" / "logs" / "workbench"
            launch_id = "b" * 32
            LaunchRepository(log_dir).save(
                launch_id,
                {
                    "workflow": "regular",
                    "status": "starting",
                    "started_at": "2026-11-27T10:00:00+00:00",
                },
            )
            (log_dir / f"{launch_id}.jsonl").write_text(
                '{"time":"2026-11-27T10:01:00+00:00","message":"研究进程已结束，结果见 Agent 状态与证据记录"}\n',
                encoding="utf-8",
            )

            restored = LaunchRepository(log_dir).current()

            self.assertEqual(restored["status"], "execution_unknown")
            self.assertEqual(restored["process_state"], "START_NOT_PROVEN")
            self.assertNotIn("result_status", restored)

    def test_older_unresolved_launch_is_not_hidden_by_newer_terminal_record(self):
        with TemporaryDirectory() as root:
            log_dir = Path(root) / "state" / "logs" / "workbench"
            old_id, new_id = "a" * 32, "b" * 32
            LaunchRepository(log_dir).save(old_id, {"status": "running"})
            LaunchRepository(log_dir).save(new_id, {"status": "exited"})
            restored = LaunchRepository(log_dir).current()
            self.assertEqual(restored["launch_id"], old_id)
            self.assertEqual(restored["status"], "execution_unknown")

    def test_corrupt_status_blocks_launch_restoration(self):
        with TemporaryDirectory() as root:
            log_dir = Path(root) / "state" / "logs" / "workbench"
            LaunchRepository(log_dir).save("a" * 32, {"status": []})
            restored = LaunchRepository(log_dir).current()
            self.assertEqual(restored["status"], "execution_unknown")
            self.assertTrue(restored["manifest_history_unreadable"])

    def test_legacy_terminal_log_does_not_hide_other_unresolved_launch(self):
        with TemporaryDirectory() as root:
            log_dir = Path(root) / "state" / "logs" / "workbench"
            old_id, new_id = "a" * 32, "b" * 32
            LaunchRepository(log_dir).save(old_id, {"status": "running"})
            LaunchRepository(log_dir).save(new_id, {"status": "starting"})
            (log_dir / f"{new_id}.jsonl").write_text(
                json.dumps(
                    {
                        "time": "2026-11-27T10:01:00+00:00",
                        "message": "研究进程已结束，结果见 Agent 状态与证据记录",
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            restored = LaunchRepository(log_dir).current()
            self.assertEqual(restored["launch_id"], old_id)
            self.assertEqual(restored["status"], "execution_unknown")

    def test_launch_manifest_rejects_untrusted_identifiers(self):
        with TemporaryDirectory() as root:
            for launch_id in ("../escape", "A" * 32, "", "not-a-uuid"):
                with self.subTest(launch_id=launch_id), self.assertRaises(ValueError):
                    LaunchRepository(root).path(launch_id)


class WorkbenchLaunchRestartGuardTests(unittest.TestCase):
    def test_restart_blocks_new_launch_until_operator_acknowledges_old_process_exit(
        self,
    ):
        with TemporaryDirectory() as root, workbench_runtime():
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            port = server.server_address[1]
            handler = handler_for(["--state-root", root], port)
            server.RequestHandlerClass = handler
            resources = handler.workspace_resources
            credentials = {
                "username": "offline@example.invalid",
                "password": "offline-secret",
            }
            application = resources.open(credentials)
            supervisor = application.supervisor
            with supervisor.lock:
                supervisor.queue_paused = True
                # Explicit launches can bypass a paused automatic queue. Keep
                # this synthetic task queued by reserving all account slots.
                resources.account.allocator.acquire("f" * 32, 8, timeout=0)
                task = application.start(
                    "super_plan", ["plan-super", "--region=USA"], None, 1
                )
                supervisor.pending.clear()
                resources.account.allocator.release("f" * 32)
                row = supervisor.tasks.load(task["task_id"])
                row["status"] = "execution_unknown"
                supervisor.tasks.save(row)
                manifest, _, lease = supervisor.tasks.launch_paths(
                    row["task_id"], row["launch_id"]
                )
                saved = json.loads(manifest.read_text(encoding="utf-8"))
                atomic_write_json(manifest, {**saved, "status": "running"})
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:

                def post(path, payload, cookie=""):
                    with closing(
                        http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    ) as connection:
                        connection.request(
                            "POST",
                            path,
                            json.dumps(payload),
                            {
                                "Origin": f"http://127.0.0.1:{port}",
                                "Content-Type": "application/json",
                                "Cookie": cookie,
                            },
                        )
                        response = connection.getresponse()
                        return (
                            response.status,
                            response.getheader("Set-Cookie"),
                            json.loads(response.read()),
                        )

                status, header, _ = post("/api/credentials", credentials)
                self.assertEqual(status, 200)
                cookie = header.split(";", 1)[0]
                request = {
                    "action": "acknowledge-interrupted",
                    "id": row["launch_id"],
                    "task_id": row["task_id"],
                }
                with SingleWriterLock(lease):
                    self.assertEqual(post("/api/research", request, cookie)[0], 409)
                status, _, acknowledged = post("/api/research", request, cookie)
                self.assertEqual(status, 200)
                self.assertEqual(acknowledged["status"], "execution_unknown")
                self.assertIn("exit_acknowledged_at", acknowledged)
                self.assertFalse(acknowledged["local_exit_verified"])
                self.assertEqual(
                    json.loads(manifest.read_text(encoding="utf-8"))["status"],
                    "superseded",
                )
                self.assertEqual(supervisor.queue_snapshot()["waiting"], ())
                self.assertEqual(resources.account.allocator.snapshot()["reserved"], 0)
            finally:
                server.shutdown()
                resources.close()
                server.server_close()
                thread.join(timeout=3)


class WorkbenchLaunchTests(unittest.TestCase):
    def test_launch_keeps_scope_and_rejects_cross_origin_and_duplicate_start(self):
        entered, release = threading.Event(), threading.Event()
        commands, child_inputs = [], []
        saved_id = "b" * 32

        def run(command, **kwargs):
            commands.append(command)
            child_inputs.append(kwargs.get("input"))
            log = Path(kwargs["env"]["ALPHA_RESEARCH_PROGRESS_FILE"])
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(
                '{"time":"2026-11-10T07:32:00Z","message":"正在规划字段诊断"}\n',
                encoding="utf-8",
            )
            entered.set()
            release.wait(5)
            return complete_workbench_child(
                command, kwargs, {"campaign_id": saved_id, "status": "budget_complete"}
            )

        with (
            TemporaryDirectory() as root,
            workbench_runtime() as account_credentials,
            patch.dict(
                os.environ,
                {
                    "ZAI_API_KEY": "offline-fixture",
                    "MOONSHOT_API_KEY": "offline-fixture",
                },
            ),
            patch.object(subprocess, "run", side_effect=run),
            patch.object(http_handler, "monotonic", return_value=100) as clock,
        ):
            config = Path(root) / "config" / "nastu_quant.json"
            config.parent.mkdir(parents=True)
            config.write_text(
                json.dumps(
                    {
                        "model_governance": {
                            "max_calls": 5,
                            "max_reported_tokens": 1000,
                            "failover": "manual",
                        }
                    }
                ),
                encoding="utf-8",
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            port = server.server_address[1]
            server.RequestHandlerClass = handler_for(["--state-root", root], port)
            resources = server.RequestHandlerClass.workspace_resources
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            origin = f"http://127.0.0.1:{port}"
            request = {
                "operation_id": "a" * 32,
                "lead": "glm",
                "executor": "kimi",
                "region": "EUR",
                "objective": "--example",
                "dataset_ids": ["risk60", "model110"],
                "delay": 1,
                "universe": "TOPCS1600",
                "ppa": True,
            }
            credentials = {
                "username": "offline@example.invalid",
                "password": "offline-secret",
            }

            def post(payload, path="/api/launch", cookie="", source=origin):
                with closing(
                    http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                ) as connection:
                    connection.request(
                        "POST",
                        path,
                        json.dumps(payload),
                        {
                            "Origin": source,
                            "Content-Type": "application/json",
                            "Cookie": cookie,
                        },
                    )
                    response = connection.getresponse()
                    return (
                        response.status,
                        response.getheader("Set-Cookie"),
                        json.loads(response.read()),
                    )

            def status():
                with closing(
                    http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                ) as connection:
                    connection.request("GET", "/api/launch")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    return json.loads(response.read())

            try:
                self.assertEqual(post(request, source="https://example.com")[0], 403)
                self.assertEqual(post(request)[0], 401)
                code, header, _ = post(credentials, "/api/credentials")
                self.assertEqual(code, 200)
                self.assertIn("Max-Age=86400", header)
                self.assertIn("HttpOnly", header)
                self.assertNotIn(credentials["password"], header)
                cookie = header.split(";", 1)[0]
                for invalid in (
                    {"region": "EUR"},
                    {**request, "executor": None},
                    {**request, "lead": "unregistered"},
                    {**request, "delay": 0},
                ):
                    self.assertEqual(post(invalid, cookie=cookie)[0], 400)
                code, _, task = post(request, cookie=cookie)
                self.assertEqual(code, 202)
                self.assertTrue(entered.wait(3))
                running = status()
                self.assertEqual(running["status"], "running")
                self.assertIn(
                    "正在规划字段诊断",
                    [event["message"] for event in running["events"]],
                )
                code, _, retry = post(request, cookie=cookie)
                self.assertEqual(code, 202)
                self.assertEqual(retry["task_id"], task["task_id"])
                self.assertEqual(
                    post({**request, "objective": "changed"}, cookie=cookie)[0], 400
                )
                self.assertEqual(len(commands), 1)
                workspace = TaskRepository(root).workspace(task["task_id"])
                saved_path = (
                    workspace / "state/research_v1_1/campaign_runs" / f"{saved_id}.json"
                )
                atomic_write_json(
                    saved_path,
                    {
                        "campaign_id": saved_id,
                        "research_contract_version": RESEARCH_CONTRACT_VERSION,
                        "status": "user_stopped",
                        "active_item": 0,
                    },
                )
                summary = saved_path.with_name(f"{saved_id}_summary.json")
                atomic_write_json(summary, {"campaign_id": saved_id})
                batch = workspace / "runs/EUR/D1/TOPCS1600/risk60/batch1"
                atomic_write_json(
                    batch / "batch_context.json",
                    {"research_id": f"regular:campaign:{saved_id}"},
                )
                intent = batch / "simulation_intent.json"
                atomic_write_json(intent, {"status": "POSTING"})

                def action(name, target, session=cookie, **selection):
                    payload = {
                        "action": name,
                        "id": target,
                        "task_id": task["task_id"],
                        **selection,
                    }
                    if name == "resume":
                        payload = {"lead": "glm", "executor": "kimi", **payload}
                    return post(payload, "/api/research", session)[0]

                self.assertEqual(action("stop", "stale-launch"), 400)
                self.assertEqual(action("delete", saved_id), 400)
                self.assertEqual(action("stop", task["launch_id"]), 202)
                stop = TaskRepository(root).stop_path(task["task_id"])
                self.assertTrue(stop.exists())
                self.assertFalse((Path(root) / "state/stop.flag").exists())
                self.assertTrue(status()["stop_requested"])
                self.assertEqual(child_inputs, [None])
                self.assertEqual(
                    account_credentials, [("offline@example.invalid", "offline-secret")]
                )
                recorded = TaskRepository(root).load(task["task_id"])
                self.assertEqual(recorded["models"]["lead"], "glm")
                self.assertEqual(recorded["models"]["executor"], "kimi")
                self.assertIn("--region=EUR", recorded["args"])
                self.assertIn("--objective=--example", commands[0])
                self.assertIn("--dataset=risk60", commands[0])
                self.assertIn("--dataset=model110", commands[0])
                self.assertNotIn("--brain-credentials-stdin", commands[0])
                self.assertNotIn(credentials["password"], json.dumps(recorded))
                release.set()
                deadline = time.monotonic() + 3
                while (
                    status()["status"] in {"queued", "running"}
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                report = status()
                self.assertEqual(report["status"], "exited")
                self.assertEqual(report["campaign_id"], saved_id)
                self.assertTrue(stop.exists())
                self.assertEqual(action("resume", saved_id, ""), 401)
                self.assertEqual(action("resume", saved_id, lead="kimi"), 400)
                entered.clear()
                self.assertEqual(action("resume", saved_id), 202)
                self.assertTrue(entered.wait(3))
                self.assertIn(f"--resume-campaign={saved_id}", commands[-1])
                deadline = time.monotonic() + 3
                while (
                    status()["status"] in {"queued", "running"}
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.01)
                self.assertTrue(batch.exists())
                # An exit receipt can precede the supervisor's final retirement.
                deadline = time.monotonic() + 3
                while task["task_id"] in resources.application.supervisor.threads and time.monotonic() < deadline:
                    time.sleep(0.01)
                deleted_code, _, deleted_body = post(
                    {"action": "delete", "id": saved_id, "task_id": task["task_id"]},
                    "/api/research", "")
                self.assertEqual(deleted_code, 200, deleted_body)
                self.assertFalse(saved_path.exists())
                self.assertFalse(summary.exists())
                self.assertFalse(batch.exists())
                self.assertFalse(TaskRepository(root).directory(task["task_id"]).exists())
                self.assertEqual(action("delete", saved_id, session=""), 400)
                for suffix in ("status", "events"):
                    with self.assertRaises(urllib.error.HTTPError) as missing:
                        urllib.request.urlopen(origin + "/api/tasks/" + task["task_id"] + "/" + suffix)
                    self.assertEqual(missing.exception.code, 404)
                self.assertEqual(action("resume", saved_id), 400)
                clock.return_value = 86500
                self.assertEqual(post(request, cookie=cookie)[0], 401)
                self.assertEqual(len(commands), 2)
            finally:
                release.set()
                server.shutdown()
                resources.close()
                server.server_close()
                thread.join(timeout=3)
