"""Native Super/Optimization readback adapter; no invented Dataset or field role."""
from pathlib import Path
from alpha_research.knowledge.experiment_interpretation import finite_metrics, experiment_interpretation
from alpha_research.simulation.repository import IntentRepository
from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.simulation.settled_evidence import settled_platform_evidence
from alpha_research.simulation.ports import CaseBinding
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.state.task_workspace import task_identity
from alpha_research.state.workspaces import WorkspaceRegistry
from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.store import file_sha256, read_json
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import write_sealed_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.knowledge.research_feedback import FeedbackProposalStore
from alpha_research.observability import get_logger
from alpha_research.workflows.native_qualification_feedback import qualification_projection

logger = get_logger(__name__)
NATIVE_FEEDBACK_PHASES = frozenset({"readback", "qualified", "analysis", "data"})


def native_store(intent_path):
    path = Path(intent_path)
    return FeedbackProposalStore(path.parent / (path.stem + "_feedback"))


def _code(value):
    return value.get("code") if isinstance(value, dict) else value


def native_feedback_proposal(runs, intent_path, *, expected_account=None, phase="readback"):
    if phase not in NATIVE_FEEDBACK_PHASES:
        raise ValueError("invalid native feedback phase")
    root = runs.root
    identity = task_identity(root)
    if identity is None or marker_path(root).exists():
        raise ValueError("native feedback requires a managed non-mock workspace")
    shared, task_id = identity
    owner = WorkspaceRegistry(shared).load(task_id)
    if owner.layout != "isolated" or not owner.owns(intent_path):
        raise ValueError("native feedback workspace mismatch")
    task = read_json(owner.directory / "task.json")
    intents = IntentRepository(root)
    intent_path = intents.resolve(intent_path)
    intent = intents.load(intent_path).snapshot
    workflow, run_id, batch_id = (intent[name] for name in ("workflow", "run_id", "batch_id"))
    if not isinstance(task, dict) or task.get("task_id") != task_id or task.get("deleted_at"):
        raise ValueError("native feedback task identity mismatch")
    embedded = task.get("workflow") == "regular" and workflow == "optimization"
    if task.get("workflow") != workflow and not embedded:
        raise ValueError("native feedback task workflow mismatch")
    source_details = None
    if workflow == "super":
        aggregate = runs.load_super(run_id)
        source_alpha_id = None
    elif workflow == "optimization":
        aggregate = runs.branch_for_intent(intent_path, run_id=run_id)
        source_details = runs.source_details(aggregate.source)
        if not aggregate.source_unchanged_verified:
            raise ValueError("optimization source integrity not verified")
        source_alpha_id = aggregate.source.alpha_id
    else:
        raise ValueError("unsupported native feedback workflow")
    execution = aggregate.execution
    _, receipt = SimulationReceiptStore(intents).readback(intent_path, source_alpha_id=source_alpha_id)
    row = receipt.rows[0]
    if (execution.simulation_intent_ref != str(intent_path) or execution.batch_id != batch_id
            or execution.readback_ref != str(receipt.receipt_ref) or execution.candidate_alpha_id != row["alpha_id"]):
        raise ValueError("native aggregate differs from original receipt")
    prereg = runs.read_evidence(execution.prereg_ref)
    proposal = prereg["proposal"]
    if fingerprint_json(proposal) != aggregate.proposal_sha256:
        raise ValueError("native preregistration proposal changed")
    request, settings = intent["request"], intent["settings"]
    native = "selection" in request
    if workflow == "super" and not native:
        raise ValueError("Super requires native selection/combo")
    code_keys = ("selection", "combo") if native else ("expression",)
    definition = ({key: request[key] for key in code_keys} if native else
                  {"expression": request["variants"][0]["expression"]})
    if any(proposal.get(key) != value for key, value in definition.items()):
        raise ValueError("native feedback differs from preregistered definition")
    if (prereg.get("settings", proposal.get("settings")) != settings
            or workflow == "optimization" and aggregate.settings != settings):
        raise ValueError("native feedback settings differ from preregistration")
    details = row["details"]
    if details.get("id") != row["alpha_id"] or row.get("success") is not True:
        raise ValueError("native readback identity incomplete")
    if not isinstance(details.get("settings"), dict) or any(
            details["settings"].get(SETTING_KEYS.get(key, key)) != value for key, value in settings.items()):
        raise ValueError("native readback settings are not fully matched")
    if native:
        if any(_code(details.get(key)) != value for key, value in definition.items()):
            raise ValueError("native selection/combo readback mismatch")
    elif _code(details.get("regular")) != definition["expression"]:
        raise ValueError("optimization expression readback mismatch")
    scope = {key: settings[key] for key in ("region", "delay", "universe")}
    platform = settled_platform_evidence(root, task_id=task_id, account_namespace=expected_account,
        binding=CaseBinding(run_id, run_id), batch_id=batch_id, label="super" if native else "production",
        rows=receipt.rows)
    platform_request = platform["request"]
    if platform_request.get("settings") != settings:
        raise ValueError("native platform ledger settings mismatch")
    if native:
        if any(platform_request["variants"][0].get(key) != value for key, value in definition.items()):
            raise ValueError("native platform ledger definition mismatch")
    elif platform_request.get("dataset_id") != request.get("dataset_id") or platform_request["variants"][0].get("expression") != definition["expression"]:
        raise ValueError("optimization platform ledger definition mismatch")
    campaign_owner = None
    if embedded:
        from alpha_research.workflows.regular.optimization_feedback_owner import campaign_optimization_owner
        if native or aggregate.source.source_type != "regular":
            raise ValueError("Regular Campaign must optimize a Regular Alpha")
        campaign_owner = campaign_optimization_owner(owner, intent_path, run_id=run_id,
            dataset_id=request.get("dataset_id"), source_alpha_id=source_alpha_id, settings=settings,
            account_namespace=platform["account_namespace"], source_expression=_code(source_details["regular"]))
    metrics = finite_metrics(details.get("is"))
    if not metrics:
        raise ValueError("native readback has no finite IS observations")
    value = {"kind": "native_research_feedback", "workflow": workflow, "task_id": task_id,
            "account_namespace": platform["account_namespace"], "scope": scope,
            "dataset_id": request.get("dataset_id") if not native else None,
            "research_id": aggregate.research_id, "run_id": run_id,
            "alpha_id": row["alpha_id"], "source_alpha_id": source_alpha_id,
            "status": "PENDING_REVIEW", "evidence_kind": "OBSERVED", "sample": "IS",
            "definition": definition, "metrics": metrics, "qualification_authority": False,
            "causal_effect_proven": False, "observed_at": intent["updated_at"],
            "source": {"intent_ref": str(intent_path), "request_sha256": intent["request_sha256"],
                       "receipt_ref": str(receipt.receipt_ref), "receipt_sha256": file_sha256(receipt.receipt_ref),
                       "prereg_ref": execution.prereg_ref, "prereg_sha256": file_sha256(Path(execution.prereg_ref)),
                       "platform": platform["source_refs"], "effective_settings": settings},
            "limitations": ["Historical expression/selection-combo IS observation; not causal, OS or qualification evidence."]}
    if campaign_owner is not None:
        value["campaign_owner"] = campaign_owner
    if phase == "qualified":
        qualification, refs = qualification_projection(runs, aggregate, workflow=workflow, alpha_id=row["alpha_id"],
            intent_ref=intent_path, readback_ref=receipt.receipt_ref)
        value["qualification_snapshot"] = qualification
        value["source"].update(refs)
        value["source"]["phase"] = phase
        value["hypothesis"] = {name: proposal[name] for name in ("hypothesis", "rationale", "failure_criterion")
                               if isinstance(proposal.get(name), str)}
        value["limitations"].append("Qualification is a recorded historical verdict, not causal attribution or fresh eligibility.")
    if phase == "analysis":
        value["source"]["phase"] = phase
        value["interpretation"] = experiment_interpretation(proposal, metrics, source_details)
        if source_details is not None:
            source_path = runs.evidence_path(aggregate.source.snapshot_ref)
            value["source"].update(source_snapshot_ref=str(source_path),
                                   source_snapshot_sha256=file_sha256(source_path))
    if phase == "data":
        if workflow != "optimization" or native or not value["dataset_id"]:
            raise ValueError("data feedback requires a Regular optimization Dataset")
        from alpha_research.workflows.optimization.contracts import _fields
        fields = _fields(definition["expression"])
        if not fields or not set(fields) <= set(_fields(_code(source_details["regular"]))):
            raise ValueError("candidate field membership differs from source")
        value.update(kind="data_feedback", evidence_kind="SEMANTIC_INFERRED",
                     field_ids=fields, expression=definition["expression"],
                     question="Recheck these expression members and their proposed roles against the pinned Dataset definitions.",
                     limitations=["Expression membership does not measure raw field properties or establish causality."])
        value["source"]["phase"] = phase
        source_path = runs.evidence_path(aggregate.source.snapshot_ref)
        value["source"].update(source_snapshot_ref=str(source_path), source_snapshot_sha256=file_sha256(source_path))
    return value


def attempt_native_feedback(runs, intent_path, *, expected_account=None, phase="readback"):
    if phase not in NATIVE_FEEDBACK_PHASES:
        raise ValueError("invalid native feedback phase")
    store = native_store(intent_path)
    path = store.safe_path("retry-" + phase + ".json")
    with SingleWriterLock(store.root / (".retry-" + phase + ".lock")):
        try:
            value = native_feedback_proposal(runs, intent_path, expected_account=expected_account, phase=phase)
            result = {"status": "PENDING_REVIEW", "proposals": [store.retain(value)]}
        except Exception as exc:
            result = {"status": "RETRY_REQUIRED", "reason": type(exc).__name__, "proposals": []}
        write_sealed_json(path, {"schema_version": 1, "phase": phase, **result})
        return result


def stage_native_feedback(runs, intent_path, *, phase="readback"):
    """Optional local outbox; failures never alter native completion."""
    try:
        if task_identity(runs.root) is None or marker_path(runs.root).exists():
            return
        result = attempt_native_feedback(runs, intent_path, phase=phase)
        if result["status"] == "RETRY_REQUIRED":
            logger.warning("原生认知反馈待重试 error_type=%s", result["reason"])
    except Exception as exc:
        logger.warning("原生认知反馈待重试 error_type=%s", type(exc).__name__)
