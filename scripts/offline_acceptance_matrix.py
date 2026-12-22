"""Offline PostgreSQL acceptance using the same synthetic transports as the integration suite."""

import json
import os
import sys
import unittest


CASES = {
    "regular_single": "database_driver",
    "regular_multi": "schedule_order_budget_held_and_stale_revision",
    "super_native": "drive_super",
    "optimization_source": "drive_optimization",
    "regular_unknown_outcome": "lost_receipt",
    "regular_reconcile": "database_driver_reconcile",
    "profile": "database_driver_profile",
    "prestudy": "database_driver_prestudy",
    "model_replay": "model_replay_receipt_and_usage_after_stop",
    "knowledge": "database_knowledge",
}


def run_matrix():
    if not os.environ.get("ALPHA_RESEARCH_TEST_PG_BIN"):
        raise RuntimeError("Isolated PostgreSQL test binaries required")
    from tests.test_postgresql_tasks import PostgreSQLTasks

    cases = {name: PostgreSQLTasks("test_" + method) for name, method in CASES.items()}
    result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(unittest.TestSuite(cases.values()))
    passed = result.wasSuccessful() and result.testsRun == len(cases) and not result.skipped
    return {"status": "ACCEPTED" if passed else "FAILED", "cases": list(cases), "executed": result.testsRun,
            "errors": len(result.errors), "failures": len(result.failures), "skipped": len(result.skipped),
            "platform_invoked": False, "provider_invoked": False, "production_authorized": False}


def main():
    report = run_matrix()
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "ACCEPTED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
