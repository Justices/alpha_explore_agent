"""Bounded multi-batch Regular case orchestration."""

from alpha_research.workflows.regular.batch_context import BatchSpec
from alpha_research.agents.decisions import DecisionIdentity
import json
from pathlib import Path

from alpha_research.state.store import atomic_write_json
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.errors import ResearchError


class CaseRunner:
    def __init__(self, *, batches, decisions, cases, stop_flag):
        self.batches = batches
        self.decisions = decisions
        self.cases = cases
        self.stop_flag = stop_flag

    def run_case(
        self,
        objective: str,
        max_batches: int,
        dataset_id: str = None,
        *,
        research_id,
        ppa_profile=False,
        diagnosis_id=None,
        remedy_id=None,
        allow_remedy_round_overrun=False,
    ) -> dict:
        """Run a bounded number of serial research batches in one case."""
        if (
            not isinstance(max_batches, int)
            or isinstance(max_batches, bool)
            or max_batches < 1
        ):
            raise ResearchError("max_batches must be a positive integer")
        if (diagnosis_id is not None or remedy_id is not None) and max_batches != 1:
            raise ResearchError(
                "a remedy reference admits exactly one new batch per command"
            )
        new_alpha_ids = []
        ppa_eligibility = {}
        candidate_datasets = []
        case_path = None
        fixed_scope = None
        identity = DecisionIdentity.for_research(research_id)
        completed = 0
        failures = []
        completed_batches = []
        unresolved_refs = []
        for number in range(max_batches):
            if self.stop_flag and self.stop_flag.exists():
                status = "USER_STOPPED"
                break
            try:
                result = self.batches.execute(
                    BatchSpec(
                        objective,
                        dataset_id=dataset_id,
                        fixed_scope=fixed_scope,
                        diagnosis_id=diagnosis_id,
                        remedy_id=remedy_id,
                        allow_remedy_round_overrun=allow_remedy_round_overrun,
                        research_id=identity.research_id,
                        ppa_profile=ppa_profile,
                    )
                )
            except Exception as exc:
                if max_batches == 1:
                    raise
                failures.append(
                    {
                        "attempt": number + 1,
                        "stage": "batch",
                        "reason": type(exc).__name__,
                    }
                )
                write_progress(
                    f"第 {number + 1} 批未完成，已记录失败 · {type(exc).__name__}"
                )
                status = "UNRESOLVED"
                if self.batches.active_batch_path is not None:
                    unresolved_refs.append(str(self.batches.active_batch_path))
                break
            if result.get("status") == "USER_STOPPED":
                status = "USER_STOPPED"
                break
            completed += 1
            completed_batches.append(
                {
                    "dataset_id": result["dataset_id"],
                    "batch_dir": result["batch_dir"],
                    "alpha_ids": result["alpha_ids"],
                }
            )
            if result.get("attribution_status") == "unresolved":
                unresolved_refs.append(str(result["batch_dir"]))
            diagnosis_id = remedy_id = None
            allow_remedy_round_overrun = False
            if fixed_scope is None:
                fixed_scope = {
                    key: result["scope"][key]
                    for key in (
                        "region",
                        "universe",
                        "delay",
                        "decay",
                        "neutralization",
                        "truncation",
                        "pasteurization",
                        "unit_handling",
                        "nan_handling",
                        "test_period",
                        "max_trade",
                    )
                }
            new_alpha_ids.extend(result["alpha_ids"])
            if ppa_eligibility:
                reaudits_path = (
                    Path(result["batch_dir"]) / "retained_candidate_audits.json"
                )
                try:
                    reaudits = json.loads(reaudits_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    reaudits = {}
                if not isinstance(reaudits, dict):
                    reaudits = {}
                for alpha_id in ppa_eligibility:
                    audit = reaudits.get(alpha_id)
                    latest = (
                        audit.get("ppa_eligibility")
                        if isinstance(audit, dict)
                        else None
                    )
                    ppa_eligibility[alpha_id] = (
                        latest
                        if isinstance(latest, dict)
                        else {
                            "status": "PENDING",
                            "operator_count": None,
                            "field_count": None,
                            "sharpe": None,
                            "failures": [],
                            "pending": ["latest_ppa_eligibility_unavailable"],
                        }
                    )
            ppa_eligibility.update(
                {
                    alpha_id: verdict["ppa_eligibility"]
                    for alpha_id, verdict in result["gate"].items()
                    if "ppa_eligibility" in verdict
                }
            )
            case_path = Path(result["case_path"])
            case = json.loads(case_path.read_text(encoding="utf-8"))
            dataset_by_batch = {
                item["batch"]: item["dataset_id"] for item in case.get("batches", [])
            }
            candidate_datasets = sorted(
                {
                    dataset_by_batch.get(item.get("batch"))
                    for item in case.get("contenders", {}).values()
                    if item.get("status") == "CANDIDATE"
                    and dataset_by_batch.get(item.get("batch"))
                }
            )
            if len(candidate_datasets) >= 3:
                status = "TARGET_REACHED"
                break
            if number + 1 == max_batches:
                continue
            try:
                decision = (
                    _decision := self.decisions.decide(
                        "decide_next",
                        {
                            "objective": objective,
                            "dataset_id": result["dataset_id"],
                            "scope": result["scope"],
                            "last_result": {
                                "dataset_id": result["dataset_id"],
                                "gate": result["gate"],
                                "attribution": result["attribution"],
                            },
                            "prior_batches": case.get("batches", []),
                            "candidate_datasets": candidate_datasets,
                        },
                        identity=identity,
                    )
                ).decision
                if (
                    decision.get("action") not in {"continue", "pause"}
                    or not isinstance(decision.get("reason"), str)
                    or not decision["reason"].strip()
                ):
                    raise ResearchError("next research decision is incomplete")
            except Exception as exc:
                failures.append(
                    {"attempt": number + 1, "stage": "decide_next", "reason": str(exc)}
                )
                write_progress("后续研究决策失败，按当前范围继续")
                continue
            atomic_write_json(
                case_path.parent / f"{case_path.stem}_decision.json",
                {"after_batch": case["batches"][-1]["batch"], **decision},
            )
            if decision["action"] == "pause":
                status = "MODEL_PAUSED"
                break
        else:
            status = (
                "USER_STOPPED"
                if self.stop_flag and self.stop_flag.exists()
                else "BATCH_LIMIT_REACHED"
                if not failures
                else "PARTIAL"
                if completed
                else "UNRESOLVED"
            )
        if case_path is not None:
            self.cases.finish(case_path.stem, status.lower())
        return {
            "status": status,
            "batches_completed": completed,
            "new_alpha_ids": new_alpha_ids,
            "candidate_datasets": candidate_datasets,
            "case_path": str(case_path),
            "completed": completed_batches,
            "unresolved_refs": unresolved_refs,
            **({"failures": failures} if failures else {}),
            **({"ppa_eligibility": ppa_eligibility} if ppa_eligibility else {}),
        }
