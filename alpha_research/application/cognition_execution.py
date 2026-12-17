"""Execute only a currently admitted zero-Simulation cognition task.

Reuse existing invocation journal, model configuration, workspace and sealed
launch lifecycle. No BRAIN Gateway, Simulation coordinator or new scheduler.
"""
import json
import os
from pathlib import Path
from alpha_research.agents.registry import load_registry
from alpha_research.application.profile_build import ProfileBuilder
from alpha_research.application.profile_build_state import ProfileBuildState
from alpha_research.application.profile_planning import model_contract
from alpha_research.application.cognition_evidence import evidence_path, verify_frozen
from alpha_research.application.cognition_decisions import RecordedCognitionDecisions
from alpha_research.application.data_cognition import DataCognition
from alpha_research.application.research_cognition import ResearchCognition
from alpha_research.application.model_factory import build_model_invocations
from alpha_research.application.model_setup import prepare_registered_model_runtime
from alpha_research.application.task_configuration import TaskConfiguration
from alpha_research.config import load_config
from alpha_research.domain.cognition_tasks import CognitionTask, validate_cognition_admission
from alpha_research.domain.profile_build import ProfileBuildRequest
from alpha_research.domain.research_contract import require_current_research_contract
from alpha_research.integrations.process.admission_client import TaskAdmissionClient
from alpha_research.knowledge.direction_discovery import ResearchDirectionDiscovery
from alpha_research.knowledge.field_semantic_discovery import FieldSemanticDiscovery
from alpha_research.knowledge.dataset_semantic_discovery import DatasetSemanticDiscovery
from alpha_research.knowledge.research_pattern_discovery import ResearchPatternDiscovery
from alpha_research.knowledge.taxonomy_discovery import TaxonomyDiscovery
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.store import StopSignals, read_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.progress import write_progress
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)


class CognitionStopped(RuntimeError):
    pass


class FrozenPartition:
    def __init__(self, partition, task, stopped):
        self.partition, self.task, self.stopped = partition, task, stopped

    def _read(self, target, scope, retain, refresh):
        if self.stopped():
            raise CognitionStopped()
        if target != self.task.target or scope != self.task.scope or retain is not True or refresh:
            raise ValueError("cognition partition differs from frozen evidence")
        return self.partition

    def field_partition(self, *, region, delay, universe, dataset_id, refresh=False, retain=False):
        return self._read({"dataset_id": dataset_id}, {"region": region, "delay": delay, "universe": universe}, retain, refresh)

    def category_partition(self, *, region, delay, universe, category_id, refresh=False, retain=False):
        return self._read({"category_id": category_id}, {"region": region, "delay": delay, "universe": universe}, retain, refresh)


class StoppablePublisher:
    def __init__(self, publisher, stopped):
        self.publisher, self.stopped = publisher, stopped

    def publish(self, key, record, *, expected):
        if self.stopped():
            raise CognitionStopped()
        return self.publisher.publish(key, record, expected=expected)


class CognitionCommandApplication:
    def __init__(self, dependencies):
        self.dependencies = dependencies

    def run(self, args, root, identity, registry_path, assignments, *, environment=None):
        try:
            return self._run(args, Path(root).resolve(), identity, registry_path, assignments,
                             os.environ if environment is None else environment)
        except CognitionStopped:
            print(json.dumps({"status": "STOPPED", "simulation_invoked": False, "alpha_submission_invoked": False}))
            return 130
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            logger.error("cognition execution unresolved error=%s", failure_detail(exc))
            print(json.dumps({"status": "UNRESOLVED", "simulation_invoked": False, "alpha_submission_invoked": False}))
            return 2

    def _run(self, args, root, identity, registry_path, assignments, environment):
        if identity is None:
            raise ValueError("cognition requires an admitted task")
        shared, task_id = identity
        tasks = TaskRepository(shared)
        with SingleWriterLock(tasks.execution_lock(task_id)):
            row = tasks.load(task_id)
            require_current_research_contract(row)
            validate_cognition_admission(row["workflow"], row["args"], row["models"], row["slots"])
            if (tasks.workspace(task_id) != root or row["status"] != "running"
                    or row["active_args"] != row["args"] or list(args.command_arguments) != row["args"]
                    or row["launch_id"] != environment.get("ALPHA_RESEARCH_TASK_LAUNCH_ID")
                    or task_id != environment.get("ALPHA_RESEARCH_TASK_ID")
                    or environment.get("ALPHA_SIMULATION_SLOTS") != "0"
                    or row["workflow"] != environment.get("ALPHA_RESEARCH_WORKFLOW")):
                raise ValueError("cognition launch admission mismatch")
            task = CognitionTask.parse(row["args"])
            TaskConfiguration(root=shared, arguments=()).verify(tasks.configuration(task_id), row)
            if (args.config is None or Path(args.config).resolve() != tasks.configuration(task_id) / "nastu_quant.json"
                    or Path(registry_path).resolve() != tasks.configuration(task_id) / "model_registry.json"):
                raise ValueError("cognition configuration path mismatch")
            selected = {"research_lead": row["models"]["lead"], "research_executor": row["models"]["executor"]}
            if assignments != selected:
                raise ValueError("cognition model roles differ from admission")
            config = prepare_registered_model_runtime(load_config(args.config), selected, registry_path)
            if fingerprint_json(config["model"]) != row["models"]["profile_sha256"]:
                raise ValueError("cognition model profile changed")
            signals = StopSignals(root / "state")
            signals.global_flag = shared / "state" / "stop.flag"
            signals.launch_flag = tasks.stop_path(task_id)
            if signals.exists():
                raise CognitionStopped()
            result_path = evidence_path(root).with_name("result.json")
            if result_path.is_symlink():
                raise ValueError("untrusted cognition result")
            if result_path.exists() and not task.profile_plan:
                saved = read_json(result_path)
                if (not is_sealed_state(saved) or saved.get("schema_version") != 1 or saved.get("task_id") != task_id
                        or saved.get("command_sha256") != fingerprint_json(row["args"])):
                    raise ValueError("invalid saved cognition result")
                print(json.dumps(saved["report"], ensure_ascii=False))
                return saved["exit_code"]
            write_progress("正在冻结认知目录证据")
            client = TaskAdmissionClient(shared / "state" / "brain-runtime.json")
            try:
                receipt = client.request("cognition-evidence", task_id=task_id, launch_id=row["launch_id"],
                                         response_timeout=1230)
            except (ValueError, RuntimeError, OSError):
                if signals.exists():
                    raise CognitionStopped()
                raise
            if task.profile_plan:
                return self._run_profile(root, shared, row, task, signals, config,
                                         registry_path, receipt, result_path)
            record = read_json(evidence_path(root))
            partition = verify_frozen(record, row)
            if receipt["record_sha256"] != record["state_sha256"] or receipt["catalog_sha256"] != partition["snapshot_sha256"]:
                raise ValueError("cognition evidence receipt mismatch")
            if signals.exists():
                raise CognitionStopped()
            provider = self.dependencies.model_client_factory(config["model"])
            invocations = build_model_invocations(provider, root / "state", governance=config["model_governance"])
            batch = evidence_path(root).parent
            def check_stop():
                if signals.exists():
                    raise CognitionStopped()
            decisions = RecordedCognitionDecisions(invocations, research_id="intelligence:" + task_id,
                                                  batch_dir=batch, allow_model=True, stopped=check_stop)
            source = FrozenPartition(partition, task, signals.exists)
            knowledge = IntelligenceRepository(ProjectLayout.discover().catalog_root(shared))
            publisher = StoppablePublisher(knowledge, signals.exists)
            write_progress("正在分析独立认知任务")
            if task.workflow == "data_cognition":
                if task.include_dataset_semantics and config["model_governance"]["max_calls"] < 2:
                    raise ValueError("Dataset semantics require a model budget of at least two calls")
                result = DataCognition(source, source, TaxonomyDiscovery(decisions), publisher,
                    field_discovery=FieldSemanticDiscovery(decisions),
                    dataset_discovery=DatasetSemanticDiscovery(decisions), knowledge=knowledge).discover_and_publish(
                    **task.scope, **task.target, maximum=task.maximum, expected=task.expected,
                    include_field_semantics=task.include_field_semantics,
                    include_dataset_semantics=task.include_dataset_semantics,
                    field_limit=min(100, max(0, config["model_governance"]["max_calls"] -
                                            (2 if task.include_dataset_semantics else 1))))
            else:
                result = ResearchCognition(source, ResearchDirectionDiscovery(decisions), publisher,
                    pattern_discovery=ResearchPatternDiscovery(decisions), knowledge=knowledge).discover_and_publish(
                    **task.scope, **task.target, maximum=task.maximum,
                    include_signal_patterns=task.include_signal_patterns)
            report = {"status": result["status"], "cognition_result_ref": str(result_path),
                      "catalog_sha256": partition["snapshot_sha256"],
                      "simulation_invoked": False, "alpha_submission_invoked": False}
            code = 2 if result["status"] in {"CONFLICT", "PARTIAL"} else 0
            write_sealed_json(result_path, {"schema_version": 1, "task_id": task_id,
                "command_sha256": fingerprint_json(row["args"]), "result": result, "report": report, "exit_code": code})
            print(json.dumps(report, ensure_ascii=False))
            return code

    def _run_profile(self, root, shared, row, task, signals, config, registry_path, receipt, result_path):
        state = ProfileBuildState(root)
        record = state.frozen(row, task)
        plan = record["plan"]
        request = ProfileBuildRequest.parse(plan["request"])
        if (receipt.get("status") != "FROZEN" or receipt["record_sha256"] != record["state_sha256"]
                or receipt["catalog_sha256"] != plan["sources"]["scope"]["sha256"]
                or model_contract(request, {"config": config, "registry": load_registry(registry_path)}) != plan["model"]):
            raise ValueError("画像任务冻结回执或模型契约不一致")

        def check_stop():
            if signals.exists():
                raise CognitionStopped()

        check_stop()
        if result_path.exists():
            saved = read_json(result_path)
            if (not is_sealed_state(saved) or saved.get("schema_version") != 1
                    or saved.get("task_id") != row["task_id"]
                    or saved.get("command_sha256") != record["command_sha256"]
                    or saved["result"]["plan_sha256"] != task.plan_sha256
                    or saved["result"]["progress_sha256"] != state.summary(plan)["progress_sha256"]):
                raise ValueError("invalid saved profile result")
        research_id = "intelligence:" + row["task_id"]
        knowledge = IntelligenceRepository(ProjectLayout.discover().catalog_root(shared))
        provider = (self.dependencies.model_client_factory(config["model"])
                    if plan["estimated_model_calls"] or plan["expansions"] else None)
        invocations = build_model_invocations(provider, root / "state", governance=config["model_governance"])

        def usage():
            return invocations.usage_status(research_id)

        def decisions(item, replay):
            return RecordedCognitionDecisions(
                invocations, research_id=research_id, batch_dir=state.directory / "profile_calls" / item["item_id"],
                stopped=check_stop, allow_model=True, replay_only=replay)

        write_progress("正在执行数据画像计划")
        result = ProfileBuilder(state, knowledge, StoppablePublisher(knowledge, signals.exists),
                                decisions=decisions, usage=usage, check_stop=check_stop).run(plan, record["rows"])
        report = {"status": result["status"], "plan_id": task.profile_plan,
                  "dataset_count": plan["dataset_count"], "catalog_sha256": plan["sources"]["scope"]["sha256"],
                  "cognition_result_ref": str(result_path), "simulation_invoked": False,
                  "alpha_submission_invoked": False}
        code = 0 if result["status"] in {"PUBLISHED", "UNCHANGED"} else 2
        if not result_path.exists():
            write_sealed_json(result_path, {"schema_version": 1, "task_id": row["task_id"],
                              "command_sha256": record["command_sha256"], "result": result,
                              "report": report, "exit_code": code})
        else:
            report, code = saved["report"], saved["exit_code"]
        print(json.dumps(report, ensure_ascii=False))
        return code
