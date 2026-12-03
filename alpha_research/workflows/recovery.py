"""Recover recorded workflow receipts and finish their qualification lifecycle."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from alpha_research.state.store import atomic_write_json
from alpha_research.simulation.intent import valid_single_readback, _digest


class WorkflowRecoveryService:
    def __init__(self, *, intents, gateway, state_root, records, qualification):
        self.intents = intents
        self.gateway = gateway
        self.root = Path(state_root).resolve()
        self.records = records
        self.qualification = qualification

    def recover(self, intent_path):
        """Resume only the recorded platform operation, then idempotently finish audit.

        READ_BACK is not a terminal workflow state: a crash may have happened after
        the receipt was saved but before the shared run/branch and Candidate pools
        were updated. Re-entry skips platform resume and completes downstream
        records from the verified local response and receipt.
        """
        from datetime import timedelta
        from alpha_research.qualification.pending_audit import record_pending_audit

        root, gateway, state_root = self.root, self.gateway, self.root
        original = Path(intent_path)
        path = original.resolve()
        if original.is_symlink() or not path.is_relative_to(root):
            raise ValueError("simulation intent outside state root or symlinked")
        record = self.intents.load(path).snapshot
        status, workflow = record.get("status"), record.get("workflow")
        if workflow not in {"super", "optimization"}:
            raise ValueError("unsupported simulation intent workflow")
        run_id, batch_id = record.get("run_id"), record.get("batch_id")
        request, settings = record.get("request"), record.get("settings")
        if (
            not isinstance(request, dict)
            or not isinstance(settings, dict)
            or not run_id
            or not batch_id
        ):
            raise ValueError("intent lacks platform recovery identifiers")
        if _digest({"request": request, "settings": settings}) != record.get(
            "request_sha256"
        ):
            raise ValueError("simulation intent request fingerprint changed")

        if status == "READ_BACK":
            try:
                receipt_ref = Path(record["receipt_ref"])
                response_ref = Path(record["response_ref"])
                receipt_path, response_path = (
                    receipt_ref.resolve(),
                    response_ref.resolve(),
                )
                if (
                    receipt_ref.is_symlink()
                    or response_ref.is_symlink()
                    or receipt_path.parent != path.parent
                    or response_path.parent != path.parent
                ):
                    raise ValueError("READ_BACK evidence must be local to its intent")
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                result = json.loads(response_path.read_text(encoding="utf-8"))
            except (KeyError, OSError, ValueError, TypeError) as exc:
                raise ValueError(
                    "READ_BACK receipt or response is missing/unreadable"
                ) from exc
            response_bytes = json.dumps(
                result, ensure_ascii=False, sort_keys=True, default=str
            ).encode("utf-8")
            if hashlib.sha256(response_bytes).hexdigest() != record.get(
                "response_sha256"
            ):
                raise ValueError("READ_BACK response fingerprint changed")
            rows = [receipt]
            response_rows = result.get("results") if isinstance(result, dict) else None
            if (
                not isinstance(response_rows, list)
                or len(response_rows) != 1
                or not isinstance(response_rows[0], dict)
                or not isinstance(receipt, dict)
                or not isinstance(receipt.get("alpha_id"), str)
                or not receipt["alpha_id"]
                or response_rows[0].get("alpha_id") != receipt.get("alpha_id")
                or not valid_single_readback(rows)
                or _digest(response_rows[0]) != _digest(receipt)
            ):
                raise ValueError("READ_BACK response and receipt do not agree")
        else:
            if status not in {"POSTING", "OUTCOME_UNKNOWN", "RESPONSE_RECEIVED"}:
                raise ValueError(f"intent status is not recoverable: {status}")
            label = (
                "super"
                if workflow == "super" or "selection" in request
                else "production"
            )
            gateway.call("set_case", case_key=run_id, run_id=run_id)
            # Resume/poll the saved runner only; never submit another simulation.
            result = gateway.call(
                "resume_simulation_batch",
                case_key=run_id,
                run_id=run_id,
                batch_id=batch_id,
                label=label,
            )
            rows = result.get("results") if isinstance(result, dict) else None
            if not valid_single_readback(rows):
                raise ValueError(
                    "platform recovery did not return one complete Alpha readback"
                )
            response_path = path.with_name(
                f"{run_id}_{batch_id}_recovered_response.json"
            )
            receipt_path = path.with_name(
                f"{run_id}_{batch_id}_recovered_readback.json"
            )
            atomic_write_json(response_path, result)
            atomic_write_json(receipt_path, rows[0])
            response_bytes = json.dumps(
                result, ensure_ascii=False, sort_keys=True, default=str
            ).encode("utf-8")
            digest = hashlib.sha256(response_bytes).hexdigest()
            if status != "RESPONSE_RECEIVED":
                self.intents.transition(
                    path,
                    expected_status=status,
                    status="RESPONSE_RECEIVED",
                    response_sha256=digest,
                    response_ref=str(response_path),
                )
            self.intents.transition(
                path,
                expected_status="RESPONSE_RECEIVED",
                status="READ_BACK",
                receipt_ref=str(receipt_path),
                response_sha256=digest,
                response_ref=str(response_path),
            )

        store = self.records

        def persist_record(kind, saved, **changes):
            previous = saved["updated_at"]
            now = datetime.now(timezone.utc)
            last = datetime.fromisoformat(previous)
            if now <= last:
                now = last + timedelta(microseconds=1)
            saved.update(changes)
            saved["updated_at"] = now.isoformat()
            store.put(kind, saved, expected_updated_at=previous)

        alpha_id = rows[0]["alpha_id"]
        details = rows[0].get("details") or rows[0]
        qualification_service = self.qualification

        if workflow == "super":
            shared = store.get("super_run", run_id)
            platform_path = Path(shared["platform_record_ref"])
            platform_run = json.loads(platform_path.read_text(encoding="utf-8"))
            audit_path = Path(
                platform_run.get("audit_ref")
                or path.with_name(f"{run_id}_recovered_audit.json")
            )
            if not audit_path.exists():
                atomic_write_json(
                    audit_path, record_pending_audit(details, workflow="super")
                )
            platform_run.update(
                status="simulated_pending_audit",
                alpha_id=alpha_id,
                runner=result.get("runner"),
                simulation_intent_ref=str(path),
                readback_ref=str(receipt_path),
                audit_ref=str(audit_path),
            )
            atomic_write_json(platform_path, platform_run)
            persist_record(
                "super_run",
                shared,
                status="simulated_pending_audit",
                candidate_alpha_id=alpha_id,
                simulation_intent_ref=str(path),
                readback_ref=str(receipt_path),
                audit_ref=str(audit_path),
                budget={
                    "limits": {"experiments": 1},
                    "reserved": {"experiments": 0},
                    "used": {"experiments": 1},
                },
            )
            qualification = qualification_service.qualify_live(
                workflow="super",
                alpha_id=alpha_id,
                candidate_ref=run_id,
                source_ref=str(audit_path),
                evidence_refs={
                    "simulation_intent": str(path),
                    "readback": str(receipt_path),
                    "audit": str(audit_path),
                    "prereg": platform_run.get("prereg_ref", ""),
                },
                fallback_details=details,
            )
            platform_run.update(
                status="candidate_evaluated",
                candidate_id=qualification["candidate_id"],
                candidate_status=qualification["candidate_status"],
                preferred_status=qualification["preferred"]["status"],
                candidate_record_ref=qualification["candidate_ref"],
                preferred_record_ref=qualification["preferred_ref"],
            )
            atomic_write_json(platform_path, platform_run)
            shared = store.get("super_run", run_id)
            persist_record(
                "super_run",
                shared,
                status="candidate_evaluated",
                candidate_alpha_id=alpha_id,
                candidate_id=qualification["candidate_id"],
                candidate_status=qualification["candidate_status"],
                preferred_status=qualification["preferred"]["status"],
                candidate_record_ref=qualification["candidate_ref"],
                preferred_record_ref=qualification["preferred_ref"],
                simulation_intent_ref=str(path),
                readback_ref=str(receipt_path),
                audit_ref=str(audit_path),
                budget={
                    "limits": {"experiments": 1},
                    "reserved": {"experiments": 0},
                    "used": {"experiments": 1},
                },
            )
            return {
                "status": "candidate_evaluated",
                "run_id": run_id,
                "candidate_alpha_id": alpha_id,
                "candidate_id": qualification["candidate_id"],
                "candidate_status": qualification["candidate_status"],
                "preferred_status": qualification["preferred"]["status"],
                "receipt_ref": str(receipt_path),
                "reconciled": True,
            }

        branch_dir = store.root / "candidate_branch"
        matches = []
        if branch_dir.exists():
            for candidate_path in branch_dir.glob("*.json"):
                candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
                if candidate.get("simulation_intent_ref") == str(path):
                    matches.append(candidate)
        if len(matches) != 1:
            raise ValueError("optimization branch cannot be uniquely linked to intent")
        branch = matches[0]
        source_ref = Path(branch["source_snapshot_ref"])
        if source_ref.is_symlink() or not source_ref.resolve().is_relative_to(root):
            raise ValueError(
                "optimization source snapshot outside state root or symlinked"
            )
        source_snapshot = json.loads(source_ref.read_text(encoding="utf-8"))
        if (
            not isinstance(source_snapshot, dict)
            or _digest(source_snapshot) != branch.get("source_snapshot_sha256")
            or source_snapshot.get("id") != branch.get("source_alpha_id")
            or alpha_id == branch.get("source_alpha_id")
        ):
            raise ValueError(
                "optimization source snapshot or independent candidate identity is invalid"
            )
        latest_source = gateway.call(
            "get_alpha_details", alpha_id=branch["source_alpha_id"]
        )

        def source_fingerprint(value):
            family = str(value.get("type") or "").upper()
            source_settings = (
                value.get("settings") if isinstance(value.get("settings"), dict) else {}
            )

            def code(item):
                return item.get("code") if isinstance(item, dict) else item

            if family == "REGULAR":
                definition = {"regular": code(value.get("regular"))}
            else:
                block = (
                    value.get("super") if isinstance(value.get("super"), dict) else {}
                )
                definition = {
                    "selection": code(value.get("selection") or block.get("selection")),
                    "combo": code(value.get("combo") or block.get("combo")),
                }
            return hashlib.sha256(
                json.dumps(
                    {
                        "id": value.get("id"),
                        "type": family,
                        "settings": source_settings,
                        **definition,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()

        if (
            not isinstance(latest_source, dict)
            or source_fingerprint(source_snapshot)
            != branch.get("source_properties_sha256")
            or source_fingerprint(latest_source)
            != branch.get("source_properties_sha256")
        ):
            raise ValueError("source Alpha definition is not verifiably unchanged")
        audit_path = Path(
            branch.get("audit_ref") or path.with_name(f"{run_id}_recovered_audit.json")
        )
        if not audit_path.exists():
            atomic_write_json(
                audit_path,
                record_pending_audit(
                    details, workflow="optimization", source=source_snapshot
                ),
            )
        report_path = Path(
            branch.get("report_ref")
            or path.with_name(f"{run_id}_recovered_optimization_report.json")
        )
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding="utf-8"))
        else:
            report = {
                "schema_version": 1,
                "workflow": "optimization",
                "source_alpha_id": branch["source_alpha_id"],
                "source_type": branch["source_type"],
                "source_snapshot_ref": branch["source_snapshot_ref"],
                "source_snapshot_sha256": branch["source_snapshot_sha256"],
                "source_properties_sha256": branch["source_properties_sha256"],
                "candidate_branch_id": branch["branch_id"],
                "candidate_alpha_id": alpha_id,
                "objective": branch["objective"],
                "rationale": branch["rationale"],
                "changes": branch["changes"],
                "simulation_intent_ref": str(path),
                "readback_ref": str(receipt_path),
                "audit_ref": str(audit_path),
                "source_unchanged_verified": True,
                "candidate_status": "simulated_pending_audit",
                "pending": [],
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        report.update(
            candidate_alpha_id=alpha_id,
            simulation_intent_ref=str(path),
            readback_ref=str(receipt_path),
            audit_ref=str(audit_path),
            source_unchanged_verified=True,
        )
        atomic_write_json(report_path, report)
        persist_record(
            "candidate_branch",
            branch,
            status="simulated_pending_audit",
            receipt_ref=str(receipt_path),
            audit_ref=str(audit_path),
            report_ref=str(report_path),
            candidate_alpha_id=alpha_id,
            source_unchanged_verified=True,
            budget={
                "limits": {"experiments": 1},
                "reserved": {"experiments": 0},
                "used": {"experiments": 1},
            },
        )
        qualification = qualification_service.qualify_live(
            workflow="optimization",
            alpha_id=alpha_id,
            candidate_ref=branch["branch_id"],
            source_ref=str(report_path),
            evidence_refs={
                "source_snapshot": branch["source_snapshot_ref"],
                "simulation_intent": str(path),
                "readback": str(receipt_path),
                "audit": str(audit_path),
                "optimization_report": str(report_path),
            },
            fallback_details=details,
        )
        report.update(
            candidate_id=qualification["candidate_id"],
            candidate_status=qualification["candidate_status"],
            preferred_status=qualification["preferred"]["status"],
            candidate_record_ref=qualification["candidate_ref"],
            preferred_record_ref=qualification["preferred_ref"],
        )
        atomic_write_json(report_path, report)
        branch = store.get("candidate_branch", branch["branch_id"])
        persist_record(
            "candidate_branch",
            branch,
            status="candidate_evaluated",
            receipt_ref=str(receipt_path),
            audit_ref=str(audit_path),
            report_ref=str(report_path),
            candidate_alpha_id=alpha_id,
            candidate_id=qualification["candidate_id"],
            candidate_status=qualification["candidate_status"],
            preferred_status=qualification["preferred"]["status"],
            candidate_record_ref=qualification["candidate_ref"],
            preferred_record_ref=qualification["preferred_ref"],
            source_unchanged_verified=True,
            budget={
                "limits": {"experiments": 1},
                "reserved": {"experiments": 0},
                "used": {"experiments": 1},
            },
        )
        return {
            "status": "candidate_evaluated",
            "candidate_alpha_id": alpha_id,
            "candidate_id": qualification["candidate_id"],
            "candidate_status": qualification["candidate_status"],
            "preferred_status": qualification["preferred"]["status"],
            "receipt_ref": str(receipt_path),
            "reconciled": True,
        }
