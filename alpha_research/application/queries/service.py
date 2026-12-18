"""Read research and task evidence without launching or advancing anything."""

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from types import SimpleNamespace

from alpha_research.application.queries.research.service import build_status_report, policy_projection
from alpha_research.application.queries.runtime_history import runtime_history
from alpha_research.application.queries.simulation_results import simulation_page
from alpha_research.application.queries.prestudy_results import prestudy_page, count_prestudy_groups
from alpha_research.application.queries.task_actions import action_projection, can_request_delete, deletion_candidate
from alpha_research.state.launch_lifecycle import exit_acknowledged
from alpha_research.config import DEFAULT_CONFIG
from alpha_research.application.queries.evaluations import evaluation_history
from alpha_research.application.queries.alpha_results import agent_page, merge_pool_entries, workspace_pool
from alpha_research.application.queries.workspace_records import workspace_bindings, scoped_bindings, matches_owner
from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query
from alpha_research.application.queries.research.progress import ResearchProgressQuery
from alpha_research.state.capacity import effective_capacity
from alpha_research.application.queries.progress import latest_pipeline_stages, recent_progress, observed_pipeline_metrics
from alpha_research.orchestration.tasks.launch_repository import LaunchRepository
from alpha_research.integrations.process.observation import ProcessObserver
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import StopSignals
from alpha_research.state.task_workspace import task_identity, task_stop_flag
from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.domain.research_contract import current_research_contract
from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS
from alpha_research.domain.simulation_limits import MAX_SLOTS
from alpha_research.simulation.intent import SimulationIntent
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.state.filesystem import LocalFileSystem as FS


def _attach_campaign_owner(row, task):
    compatible = current_research_contract(task) and row.get("contract_compatible", True)
    models = task.get("models")
    result = {
        **row,
        "task_id": task["task_id"],
        "contract_compatible": compatible,
        "models": {key: models.get(key) for key in ("lead", "executor")}
        if isinstance(models, dict) else {},
    }
    if not compatible:
        result.update(resumable=False, can_enable_continuation=False)
    return result


def _ambiguous_campaign_owner(row):
    result = {
        **row,
        "status": "ownership_ambiguous",
        "resumable": False,
        "can_enable_continuation": False,
    }
    result.pop("task_id", None)
    return result


def _task_scope(row):
    """Display only explicitly recorded CLI scope; never infer platform defaults."""
    names = {"region", "delay", "universe", "dataset", "category", "alpha-id", "objective", "max-batches",
             "profile-plan"}
    args = row.get("args") or []
    scope = {}
    datasets = []
    for index, arg in enumerate(args):
        if not isinstance(arg, str) or not arg.startswith("--"):
            continue
        name, sep, value = arg[2:].partition("=")
        if name not in names:
            continue
        if not sep:
            value = args[index + 1] if index + 1 < len(args) else None
        if isinstance(value, str) and value and not value.startswith("--"):
            if name == "dataset":
                datasets.append(value)
            scope[name.replace("-", "_")] = value
    if len(datasets) > 1:
        scope.update(dataset=datasets[0], dataset_ids=datasets)
    return scope


def _task_kind(row):
    workflow = row.get("workflow", "")
    args = row.get("args") or []
    if workflow.endswith("_plan"):
        return "plan"
    if workflow in COGNITION_WORKFLOWS:
        return "cognition"
    if args and args[0] == "prestudy-fields":
        return "prestudy"
    return "alpha" if workflow in {"regular", "super", "optimization"} else "other"


class QueryService:
    def __init__(self, *, root, tasks=None, runtime=None):
        self.root = Path(root).resolve()
        self.tasks = tasks
        self.runtime = runtime

    def research(self, root=None, config=None, identity=None):
        root = Path(root) if root is not None else self.root
        stop = StopSignals(root / "state")
        identity = identity or task_identity(root)
        if identity:
            shared, task_id = identity
            stop.global_flag = shared / "state" / "stop.flag"
            stop.launch_flag = task_stop_flag(shared, task_id)
        return build_status_report(
            SimpleNamespace(config=config),
            root,
            stop,
            candidate_pool_type=CandidatePool,
            record_store_type=ResearchRecordStore,
            policy_hash_fn=policy_hash,
            campaign_can_resume_fn=campaign_can_resume,
        )

    def task(self, task_id, *, task_record=None, binding=None):
        task_record = self.tasks.load(task_id) if task_record is None else task_record
        binding = self.tasks.binding(task_id) if binding is None else binding
        if (not isinstance(task_record, dict) or task_record.get("task_id") != task_id
                or binding.task_id != task_id):
            raise ValueError("task query binding identity mismatch")
        if task_record.get("workflow") in COGNITION_WORKFLOWS:
            from alpha_research.application.queries.cognition import cognition_status
            return cognition_status(task_record, binding.root)
        report = self.research(
            binding.root,
            config=binding.configuration / "nastu_quant.json",
            identity=(self.tasks.root, task_id),
        )
        if binding.layout == "shared":
            for key, values in report.items():
                if isinstance(values, list):
                    report[key] = (
                        [row for row in values if binding.includes_record(row)]
                        if key != "unfinished_batches"
                        else [path for path in values if binding.owns(path)]
                    )
            pool = report["global_alpha_pool"]
            pool["entries"] = [
                row
                for row in pool.get("entries", [])
                if any(
                    source["candidate_id"] == row["candidate_id"]
                    and binding.includes_record(source)
                    for source in row.get("sources", [])
                )
            ]
            self._pool_counts(pool)
            report["candidates"] = [
                row for row in pool["entries"] if row["candidate_status"] == "CANDIDATE"
            ]
            report["preferred"] = [
                row
                for row in report["candidates"]
                if row["preferred_status"] == "PREFERRED"
            ]
        compatible = current_research_contract(task_record)
        for row in report.get("campaigns", []):
            if not compatible:
                row.update(contract_compatible=False, resumable=False,
                           can_enable_continuation=False)
        for key in ("super_runs", "candidate_branches", "optimization_sources"):
            for row in report.get(key, []):
                row["contract_compatible"] = compatible
        reader = getattr(self.runtime, "task_occupancy_timing", None)
        timing = reader(task_id) if callable(reader) else None
        report["retained_occupancy_timing"] = timing if isinstance(timing, dict) else None
        return report

    def owner_for(self, target, task_id, *, with_binding=False):
        if not isinstance(target, str) or not target.strip() or "\x00" in target:
            raise ValueError("研究目标无效")
        try:
            task = self.tasks.load(task_id)
        except FileNotFoundError as exc:
            raise ValueError("研究记录不存在或已删除") from exc
        values = {task["task_id"], task["launch_id"]}
        values.update(
            value
            for key, value in (task.get("outcome") or {}).items()
            if key in {"campaign_id", "run_id", "simulation_intent_ref", "record_ref"}
            and isinstance(value, str)
        )
        binding = self.tasks.binding(task["task_id"])
        workspace = binding.root
        owns_path = Path(target).is_absolute() and binding.owns(target)
        owns_campaign = (
            len(target) == 32
            and all(c in "0123456789abcdef" for c in target)
            and (
                workspace / "state" / "research_v1_1" / "campaign_runs"
                / (target + ".json")
            ).is_file()
            and binding.owns(
                workspace / "state/research_v1_1/campaign_runs" / (target + ".json")
            )
        )
        if target not in values and not owns_path and not owns_campaign:
            raise ValueError("研究记录未唯一绑定到受管任务")
        return (task, binding) if with_binding else task

    def observed_task(self, row, active=(), *, binding=None):
        if row["task_id"] not in active and row["status"] in {
            "running",
            "recovering",
            "execution_unknown",
        }:
            binding = self.tasks.binding(row["task_id"]) if binding is None else binding
            return {
                **row,
                **ProcessObserver().inspect(
                    binding.root,
                    row["launch_id"],
                    workflow=row["active_workflow"],
                    execution_lock=binding.execution_lock,
                ),
            }
        return row

    def launches(self, *, active=(), limit=50):
        rows = []
        for task in self.tasks.list():
            binding = self.tasks.binding(task["task_id"])
            for launch in LaunchRepository(self.tasks.logs(task["task_id"])).history(limit=limit):
                current = launch["launch_id"] == task["launch_id"]
                if binding.layout == "shared" and not (
                    current
                    or launch.get("task_id") == task["task_id"]
                    or binding.owns(
                        self.tasks.logs(task["task_id"])
                        / (launch["launch_id"] + ".launch.json")
                    )
                ):
                    continue
                projection = (
                    self.observed_task(task, active)
                    if current
                    else LaunchRepository(self.tasks.logs(task["task_id"])).observe(
                        launch, execution_lock=binding.execution_lock
                    )
                )
                rows.append(
                    {
                        **launch,
                        **(projection.get("outcome") or {}),
                        **projection,
                        "task_id": task["task_id"],
                        "events": self.events(task["task_id"]) if current else [],
                    }
                )
        return sorted(
            rows,
            key=lambda row: (
                row.get("updated_at", row.get("started_at", "")),
                row["launch_id"], row["task_id"],
            ),
            reverse=True,
        )[:limit]

    def launch_history(self, *, active=(), page=1, page_size=20, q=""):
        validate_page(page, page_size)
        if not isinstance(q, str) or len(q) > 200:
            raise ValueError("启动历史搜索无效")
        rows = self.launches(active=active, limit=None)
        needle = q.strip().casefold()
        if needle:
            rows = [row for row in rows if any(needle in str(row.get(key) or "").casefold()
                    for key in ("launch_id", "task_id", "workflow", "status"))]
        return page_rows(rows, page=page, page_size=page_size)

    def campaign_summary(self, campaign_id, task_id, *, page=1, page_size=20, q="", direction="desc"):
        validate_page(page, page_size)
        needle = validate_search(q, direction)
        workspace = self.root
        if task_id:
            _, binding = self.owner_for(campaign_id, task_id, with_binding=True)
            workspace = binding.root
        path, _ = CampaignRepository(workspace, ResearchRecordStore(workspace)).load(
            campaign_id
        )
        summary = read_trusted_json(
            path.with_name(f"{campaign_id}_summary.json"),
            label="campaign research summary",
        )
        if not isinstance(summary, dict):
            raise ValueError("研究复盘记录格式无效")
        attempts = summary.get("research_attempts", [])
        if attempts is None:
            attempts = []
        if not isinstance(attempts, list):
            raise ValueError("研究漏斗尝试记录格式无效")
        rows = [row for row in attempts if isinstance(row, dict) and matches_query(
            row, needle, ("attempt", "item_index", "dataset_id", "region", "universe",
                          "attempt_status", "generation_outcome")
        )]
        if direction == "desc":
            rows.reverse()
        selected = page_rows(rows, page=page, page_size=page_size)
        from alpha_research.workflows.regular.campaign.funnel_report import dataset_funnels
        summary["dataset_funnels"] = dataset_funnels(attempts)
        summary["research_attempts"] = selected["items"]
        summary["research_attempts_total"] = selected["total"]
        summary["research_attempts_page"] = {
            key: selected[key] for key in ("page", "page_size", "total", "total_pages")
        }
        return summary

    def campaign_detail(self, campaign_id, task_id, *, view="subtasks", page=1, page_size=20,
                        q="", direction="asc"):
        validate_page(page, page_size)
        needle = validate_search(q, direction)
        if view not in {"subtasks", "unresolved", "unselected_datasets", "selected_datasets"}:
            raise ValueError("Campaign 详情视图无效")
        workspace = self.root
        if task_id:
            _, binding = self.owner_for(campaign_id, task_id, with_binding=True)
            workspace = binding.root
        _, saved = CampaignRepository(workspace, ResearchRecordStore(workspace)).load(campaign_id)
        if view == "subtasks":
            rows = saved.get("subtasks") or []
        elif view == "selected_datasets":
            request = saved.get("request")
            rows = request.get("dataset_ids", []) if isinstance(request, dict) else []
        else:
            plan = saved.get("plan")
            plan = plan if isinstance(plan, dict) else {}
            rows = (plan.get("unresolved") or []) if view == "unresolved" else (plan.get("unselected_dataset_ids") or [])
        if not isinstance(rows, list):
            raise ValueError("Campaign 详情记录格式无效")
        if view in {"unselected_datasets", "selected_datasets"}:
            rows = [{"dataset_id": value} for value in rows if isinstance(value, str)]
        else:
            rows = [row for row in rows if isinstance(row, dict)]
        keys = ("dataset_id", "id", "status", "reason", "message", "item_index", "alpha_id")
        rows = [row for row in rows if matches_query(row, needle, keys)]
        rows.sort(key=lambda row: str(row.get("dataset_id") or row.get("id") or row.get("item_index") or ""),
                  reverse=direction == "desc")
        return {"campaign_id": campaign_id, "task_id": task_id or None, "view": view,
                **page_rows(rows, page=page, page_size=page_size)}

    def data_profiles(self, **params):
        if self.runtime is None:
            raise ValueError("平台工作区尚未绑定账号")
        from alpha_research.application.queries.data_profiles import DataProfiles
        if params.get("kind") == "diagnostic_gaps":
            params.pop("kind")
            return DataProfiles(self.runtime).diagnostic_gaps(**params)
        if params.get("kind") == "family_members":
            params.pop("kind")
            return DataProfiles(self.runtime).family_members(**params)
        if params.get("kind") in {"dataset_profile", "scope_dataset_taxonomy"}:
            if (params.pop("kind") == "dataset_profile") != bool(params.get("dataset_id")):
                raise ValueError("画像对象与查询范围不一致")
            return DataProfiles(self.runtime).dataset_profile(**params)
        return DataProfiles(self.runtime).query(**params)

    def merge_catalog_field_profiles(self, result):
        if self.runtime is None:
            return {**result, "knowledge_status": "UNAVAILABLE"}
        from alpha_research.application.queries.data_profiles import DataProfiles
        try:
            return {**DataProfiles(self.runtime).merge_catalog_fields(result),
                    "knowledge_status": "AVAILABLE"}
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            # Optional local knowledge cannot suppress verified platform rows.
            return {**result, "knowledge_status": "UNAVAILABLE"}

    def prestudy_results(self, **params):
        return prestudy_page(self.tasks, **params)

    def simulation_results(self, **params):
        return simulation_page(self.root, self.tasks, **params)

    def alpha_results(self, **params):
        return agent_page(self.root, self.tasks, **params)

    def evaluation_history(self, **params):
        return evaluation_history(self.root, self.tasks, **params)

    def runtime_history(self, **params):
        return runtime_history(self.root, self.tasks, **params)

    def workspace_view(self, view, config=None):
        if view == "full":
            return self.workspace_report(config=config)
        if view == "policy":
            return {"qualification_policy": policy_projection(policy_hash(DEFAULT_CONFIG))}
        if view != "overview":
            raise ValueError("Agent 状态视图无效")
        bindings = workspace_bindings(self.tasks)
        pool = workspace_pool(self.root, self.tasks, bindings=bindings)
        # Overview is a bounded preview, not a full research history.
        def preview(rows, keys):
            return [{key: row.get(key) for key in keys} for row in rows]
        campaigns = self.campaign_history(page_size=20, bindings=bindings)
        native = self.runtime_history(page_size=20, bindings=bindings)
        audits = self.evaluation_history(kind="candidate", page_size=20, bindings=bindings)
        result = {
            "global_alpha_pool": {key: pool.get(key) if pool["status"] == "available" or key == "status" else None
                                  for key in ("status", "alpha_count", "candidate_count", "preferred_count")},
            "campaigns": preview(campaigns["items"], ("campaign_id", "status")),
            "candidate_evaluations": preview(audits["rows"], ("alpha_id", "status", "candidate_status")),
            "super_runs": [], "candidate_branches": [], "optimization_sources": [], "optimization_runs": [],
            "preview": {"campaigns_total": campaigns["total"], "runtime_total": native["total"],
                        "audits_total": audits["total"], "limit_per_section": 20},
        }
        for item in native["items"]:
            result[item["kind"]].extend(preview([item["record"]], ("id", "run_id", "branch_id", "status", "candidate_status")))
        return result

    def workspace_report(self, config=None):
        report = self.research(config=config)
        if self.tasks is None:
            return report
        bindings = workspace_bindings(self.tasks)
        shared = [(task, binding) for task, binding in bindings if binding.layout == "shared"]
        for key, values in report.items():
            if isinstance(values, list):
                for index, row in enumerate(values):
                    if not isinstance(row, dict):
                        continue
                    owners = [task for task, binding in shared if binding.includes_record(row)]
                    if len(owners) == 1:
                        owner = owners[0]
                        if key == "campaigns":
                            row.update(_attach_campaign_owner(row, owner))
                        else:
                            row["task_id"] = owner["task_id"]
                            if key in {"super_runs", "candidate_branches", "optimization_sources"}:
                                compatible = current_research_contract(owner)
                                row["contract_compatible"] = compatible and row.get("contract_compatible", True)
                    elif owners and key == "campaigns":
                        values[index] = _ambiguous_campaign_owner(row)
                    elif owners and key in {"super_runs", "candidate_branches", "optimization_sources", "optimization_runs"}:
                        row.pop("task_id", None)
                        row.update(contract_compatible=False, ownership_ambiguous=True)
        for task, binding in bindings:
            if binding.layout == "shared" or task.get("workflow") in COGNITION_WORKFLOWS:
                continue
            snapshot = self.task(task["task_id"], task_record=task, binding=binding)
            for key, values in snapshot.items():
                if isinstance(values, list):
                    report[key].extend(
                        {**item, "task_id": task["task_id"]}
                        if isinstance(item, dict)
                        else item
                        for item in values
                    )
            pool = snapshot["global_alpha_pool"]
            if pool["status"] != "available":
                report["global_alpha_pool"]["status"] = "unavailable"
            report["global_alpha_pool"].setdefault("entries", []).extend(
                {**item, "task_id": task["task_id"]} for item in pool.get("entries", [])
            )
        pool = report["global_alpha_pool"] = merge_pool_entries(report["global_alpha_pool"])
        report["candidates"] = [
            row for row in pool["entries"] if row["candidate_status"] == "CANDIDATE"
        ]
        report["preferred"] = [
            row
            for row in report["candidates"]
            if row["preferred_status"] == "PREFERRED"
        ]
        return report

    @staticmethod
    def _pool_counts(pool):
        pool["alpha_count"] = len(pool["entries"])
        pool["candidate_count"] = sum(
            row["candidate_status"] == "CANDIDATE" for row in pool["entries"]
        )
        pool["preferred_count"] = sum(
            row["candidate_status"] == "CANDIDATE"
            and row["preferred_status"] == "PREFERRED"
            for row in pool["entries"]
        )

    def events(self, task_id, *, row=None):
        row = self.tasks.load(task_id) if row is None else row
        return recent_progress(self.tasks.logs(task_id) / (row["launch_id"] + ".jsonl"))

    def capacity(self):
        if self.runtime is None:
            return {
                "scheduler": {
                    "limit": MAX_SLOTS,
                    "reserved": None,
                    "effective_available": None,
                    "allocations": {},
                    "status": "unavailable",
                },
                "platform": {"pending": None, "by_task": {}, "status": "unavailable"},
            }
        allocation = self.runtime.allocator.snapshot()
        platform = self.runtime.capacity_snapshot()
        return {
            "scheduler": {
                **allocation,
                "effective_available": effective_capacity(
                    allocation["allocations"], platform
                ),
            },
            "platform": platform,
        }

    def slot_status(self, queue):
        """Account capacity and queued task count, without per-task telemetry."""
        capacity = self.capacity()
        allocation, platform = capacity["scheduler"], capacity["platform"]
        # Preserve the old /api/slots meaning even when the supervisor is paused
        # or absent: count persisted/observed queued tasks, not only its queue.
        waiting = sum(row.get("status") == "queued" for row in self.tasks.list())
        return {"limit": allocation["limit"], "reserved": allocation["reserved"],
                "allocations": allocation["allocations"], "pending": platform["pending"],
                "available": allocation["effective_available"],
                "queue_paused": queue["paused"], "waiting": waiting}

    def campaign_history(self, *, page=1, page_size=20, q="", direction="desc", bindings=None, task_id=None, owner="all"):
        validate_page(page, page_size)
        needle = validate_search(q, direction)
        rows = ResearchProgressQuery(self.root).campaigns()
        bindings = scoped_bindings(self.tasks, bindings, task_id=task_id, owner=owner)
        shared = [(task, binding) for task, binding in bindings if binding.layout == "shared"]

        # Same ownership rule as workspace_report: only a uniquely matching
        # shared workspace owns a historical row; isolated workspaces own theirs.
        projected = []
        for row in rows:
            owners = [task for task, binding in shared if binding.includes_record(row)]
            if len(owners) == 1:
                projected.append(_attach_campaign_owner(row, owners[0]))
            elif owners:
                projected.append(_ambiguous_campaign_owner(row))
            else:
                projected.append(row)
        for task, binding in bindings:
            if binding.layout != "shared":
                projected.extend(_attach_campaign_owner(row, task) for row in ResearchProgressQuery(binding.root).campaigns())
        projected = [row for row in projected if matches_owner(row, task_id=task_id, owner=owner) and matches_query(
            {**row, "region": (row.get("request") or {}).get("region")},
            needle, ("campaign_id", "task_id", "status", "region"))]
        projected.sort(key=lambda row: (str(row.get("campaign_id") or ""),
                                        str(row.get("task_id") or ""),
                                        str(row.get("path") or "")), reverse=direction == "desc")
        return page_rows(projected, page=page, page_size=page_size)

    def task_list(self, queue, *, page=None, page_size=20, q="", direction="desc", view="full", kind="all"):
        if view not in {"full", "summary"} or kind not in {"all", "alpha", "cognition", "prestudy", "plan"}:
            raise ValueError("任务视图或类别无效")
        needle = validate_search(q, direction)
        if page is not None:
            validate_page(page, page_size)
        source_rows = self.tasks.list()
        if kind != "all":
            source_rows = [row for row in source_rows if _task_kind(row) == kind]
        active = queue.get("active", ())
        bindings = {}

        def observe(row):
            task_id = row["task_id"]
            binding = None
            if task_id not in active and row["status"] in {"running", "recovering", "execution_unknown"}:
                binding = self.tasks.binding(task_id)
                bindings[task_id] = binding
            return self.observed_task(row, active, binding=binding)

        if page is not None and not needle:
            # The common unfiltered poll sorts and slices persisted task metadata
            # before touching process leases or loading per-task telemetry.
            source_rows.sort(key=lambda row: (row["created_at"], row["task_id"]),
                             reverse=direction == "desc")
            pagination = page_rows(source_rows, page=page, page_size=page_size)
            rows = [observe(row) for row in pagination["items"]]
            pagination["items"] = rows
        else:
            # Search retains observed-status semantics; the query may match a
            # ProcessObserver-derived execution_unknown/exited status.
            rows = [observe(row) for row in source_rows]
            rows = [row for row in rows if matches_query(
                row, needle, ("task_id", "task_name", "workflow", "status", "launch_id", "args"))]
            rows.sort(key=lambda row: (row["created_at"], row["task_id"]),
                      reverse=direction == "desc")
            pagination = page_rows(rows, page=page, page_size=page_size) if page is not None else {}
            if pagination:
                rows = pagination["items"]
        capacity = self.capacity()
        allocation, pending = capacity["scheduler"], capacity["platform"]
        for row in rows:
            task_id = row["task_id"]
            binding = bindings.get(task_id)
            if binding is None and (view == "full" or (deletion_candidate(row) and _task_kind(row) == "alpha")):
                binding = self.tasks.binding(task_id)
            self._task_projection(row, binding, queue, allocation, pending, detailed=view == "full")
        return {
            "enabled": True,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "queue_paused": queue["paused"],
            **capacity,
            **pagination,
            "items": rows,
        }

    def _task_projection(self, row, binding, queue, allocation, pending, *, detailed=True):
        task_id = row["task_id"]
        row["task_kind"] = _task_kind(row)
        row["task_scope"] = _task_scope(row)
        row["contract_compatible"] = current_research_contract(row)
        row["reserved_slots"] = (
            allocation["allocations"].get(task_id, 0)
            if self.runtime is not None
            else None
        )
        if row["status"] in {"queued", "running", "recovering"}:
            row["scheduler_state"] = (
                "admitted" if self.runtime is not None and task_id in allocation["allocations"] else "waiting"
            )
        if row["status"] == "queued" and not row["contract_compatible"]:
            row["scheduler_state"] = "incompatible"
        row["queue_position"] = (
            queue["waiting"].index(task_id) + 1
            if task_id in queue["waiting"]
            else None
        )
        row["pending_simulations"] = (
            pending["by_task"].get(task_id, 0) if self.runtime is not None else None
        )
        if row["status"] == "execution_unknown" and binding is not None:
            row["exit_confirmed"] = exit_acknowledged(row, binding.root)
        if not detailed:
            row["can_request_delete"] = (binding is not None and row["task_kind"] == "alpha"
                                         and can_request_delete(row, binding))
            return row
        row.update(action_projection(row, binding))
        row["expression_queue"] = self.expression_queue(task_id, binding=binding)
        row["native_simulations"] = self.native_simulations(task_id, binding=binding)
        events = self.events(task_id, row=row) if row.get("launch_id") else []
        row["pipeline_stages"] = latest_pipeline_stages(events)
        row["pipeline_metrics"] = observed_pipeline_metrics(events)
        # Account-owned HTTP metrics are not in the child launch log.
        runtime_observations = None
        if self.runtime is not None and row.get("launch_id"):
            reader = getattr(self.runtime, "runtime_observations", None)
            if callable(reader):
                snapshot = reader(task_id, row["launch_id"])
                if isinstance(snapshot, dict):
                    runtime_observations = snapshot
        row["runtime_observations"] = runtime_observations
        return row

    def task_view(self, task_id, queue):
        """Read one task using the list's authoritative lifecycle projection."""
        binding = self.tasks.binding(task_id)
        row = self.observed_task(self.tasks.load(task_id), queue.get("active", ()), binding=binding)
        capacity = self.capacity()
        return self._task_projection(row, binding, queue, capacity["scheduler"], capacity["platform"])

    def native_simulations(self, task_id, *, binding=None):
        """Read current native intent states, not fabricated Regular groups."""
        binding = self.tasks.binding(task_id) if binding is None else binding
        root = binding.root / "state" / "research_v1_1"
        results = {}
        for workflow, directory in (("super", "super_runs"), ("optimization", "optimization")):
            folder = root / directory
            if any(path.is_symlink() for path in (folder, *folder.parents)):
                continue
            counts = dict(prepared=0, submitted=0, read_back=0, unresolved=0,
                          stopped=0, unreadable=0)
            for path in folder.glob("*_simulation_intent.json"):
                if binding.layout == "shared":
                    try:
                        if path.is_symlink() or not binding.owns(path):
                            continue
                    except (OSError, ValueError, KeyError, TypeError, AttributeError):
                        # Never count a record whose task ownership is unverified.
                        continue
                try:
                    if path.is_symlink() or not path.is_file():
                        raise ValueError("unsafe native intent path")
                    intent = SimulationIntent.from_record(read_trusted_json(path, label="native simulation intent"))
                    if intent.snapshot["workflow"] != workflow:
                        raise ValueError("native intent workflow mismatch")
                    bucket = {"PREPARED": "prepared", "POSTING": "submitted",
                              "RESPONSE_RECEIVED": "submitted", "READ_BACK": "read_back",
                              "OUTCOME_UNKNOWN": "unresolved",
                              "STOPPED_BEFORE_SUBMISSION": "stopped"}[intent.status]
                    counts[bucket] += 1
                except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
                    counts["unreadable"] += 1
            if any(counts.values()):
                results[workflow] = counts
        return results

    def expression_queue(self, task_id, *, binding=None):
        binding = self.tasks.binding(task_id) if binding is None else binding
        runs = binding.root / "runs"
        counts = {
            "published_groups": 0,
            "published_expressions": 0,
            "waiting": 0,
            "submitted": 0,
            "read_back": 0,
            # Subset of read_back, not an additional simulation state/slot.
            "qualification_pending": 0,
            "unresolved": 0,
            "budget_skipped": 0,
        }
        if not FS.is_symlink_free(runs):
            counts["unresolved"] += 1
            return counts
        probe_plans = []
        for path in FS.rglob(runs, "*plan.json"):
            if path.name == "probe_plan.json":
                probe_plans.append(path)
                continue
            if path.name != "field_research_plan.json":
                continue
            if path.is_symlink():
                counts["unresolved"] += 1
                continue
            try:
                if binding.layout == "shared":
                    context = read_trusted_json(path.parent / "batch_context.json", label="field batch context")
                    if not isinstance(context, dict):
                        raise ValueError("unreadable field batch context")
                    if context.get("research_id") != binding.research_id:
                        continue
                plan = read_trusted_json(path, label="field research plan")
                if not isinstance(plan, dict) or plan.get("schema_version") != 2:
                    raise ValueError("unreadable field plan")
                groups = plan.get("groups")
                if not isinstance(groups, list) or any(
                    not isinstance(entry, dict)
                    or type(entry.get("size")) is not int or entry["size"] <= 0
                    or type(entry.get("group")) not in (int, str)
                    for entry in groups
                ):
                    raise ValueError("unreadable field plan groups")
                for entry in groups:
                    counts["published_groups"] += 1
                    counts["published_expressions"] += entry["size"]
                    batch = path.parent
                    suffix = hashlib.sha256(
                        f"{batch.name}:{entry['group']}".encode()
                    ).hexdigest()[:8]
                    child = batch / "execution" / f"{batch.name[:-8]}{suffix}"
                    intent = child / "simulation_intent.json"
                    failure_path = child / "execution_failure.json"
                    if any(path.is_symlink() for path in (batch, child.parent, child, failure_path, intent)):
                        counts["unresolved"] += 1
                        continue
                    if failure_path.is_file():
                        failure = read_trusted_json(failure_path, label="field execution failure")
                        if (isinstance(failure, dict) and not intent.exists() and failure.get("status") == "UNSUBMITTED"
                                and failure.get("reason") == "simulation_budget_insufficient_family"
                                and failure.get("group_sha256") == entry.get("sha256")):
                            counts["budget_skipped"] += 1
                        else:
                            counts["unresolved"] += 1
                    elif intent.is_file():
                        status = read_trusted_json(intent, label="field simulation intent")["status"]
                        bucket = {
                            "READ_BACK": "read_back",
                            "PREPARED": "waiting",
                            "POSTING": "submitted",
                            "RESPONSE_RECEIVED": "submitted",
                        }.get(status, "unresolved")
                        counts[bucket] += 1
                        if status == "READ_BACK":
                            result_path = child / "results.json"
                            if result_path.is_symlink() or not result_path.is_file():
                                counts["qualification_pending"] += 1
                    else:
                        counts["waiting"] += 1
            except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                counts["unresolved"] += 1
        # Independent prestudy cannot also publish production groups. Avoid
        # reading every diagnostic context in ordinary production campaigns.
        if probe_plans and not counts["published_groups"]:
            count_prestudy_groups(binding, counts, probe_plans)
        return counts
