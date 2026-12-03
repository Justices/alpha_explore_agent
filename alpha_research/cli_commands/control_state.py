"""Adapters for local state, candidate-pool and maintenance commands."""

import json
import sys

from alpha_research.config import is_default_config_path, load_config
from alpha_research.workflows.regular.batch_catalog import BatchCatalog
from alpha_research.workflows.regular.case_evidence import CaseEvidenceStore
from alpha_research.workflows.regular.case_repository import CaseRepository
from alpha_research.state.operation_lock import SubmissionGateError
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import update_stop_flag
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.cli_commands.status import run_status_command


def dispatch_state_control(args, root, stop_flag):
    if args.command in {"stop", "resume"}:
        try:
            update_stop_flag(stop_flag, args.command == "stop")
        except (OSError, SubmissionGateError, ValueError) as exc:
            # A symlinked stop flag is unsafe and cannot be overwritten.
            print(f"stop state not changed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"stopped": args.command == "stop"}))
        return 0
    if args.command == "rebuild-pools":
        try:
            config_path = args.config or root / "config" / "nastu_quant.json"
            cfg = load_config(
                config_path,
                initialize=(
                    args.config is None or is_default_config_path(config_path, root)
                ),
            )
            with SingleWriterLock(root / "state" / "agent.lock"):
                index = CandidatePool(ResearchRecordStore(root)).sync_index(
                    current_policy_sha256=policy_hash(cfg)
                )
        except (OSError, ValueError, KeyError, TypeError, WriterLockError) as exc:
            print(f"pool rebuild failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(index, ensure_ascii=False))
        return 0
    if args.command == "status":
        return run_status_command(args, root, stop_flag)
    if args.command == "void":
        try:
            with SingleWriterLock(root / "state" / "agent.lock"):
                batches = BatchCatalog(
                    runs_root=root / "runs",
                    case_evidence=CaseEvidenceStore(root / "runs"),
                    cases=CaseRepository(root / "state"),
                )
                record = batches.void_batch(args.batch_dir, args.reason)
            print(json.dumps(record, ensure_ascii=False))
            return 0
        except Exception as exc:
            print(f"void rejected: {exc}", file=sys.stderr)
            return 1
    return None
