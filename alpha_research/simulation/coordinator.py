"""One write-ahead submission and receipt boundary for research workflows."""

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort

import hashlib
import json
import time
from alpha_research.progress import write_pipeline_progress, elapsed_since_intent_state

from alpha_research.simulation.receipts import (
    SimulationReadbackError,
    SimulationResponse,
    SimulationReadback,
    SimulationReceiptStore,
    valid_single_readback,
)
from alpha_research.state.store import atomic_write_json
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)


class SimulationStopped(RuntimeError):
    """Local stop was observed before this submission entered POSTING."""


class SimulationCoordinator:
    def __init__(self, *, gateway, intents, stop_token=None, in_flight=None, budget=None):
        self.gateway = gateway
        self.intents = intents
        self.receipts = SimulationReceiptStore(intents)
        self.stop_token = stop_token
        self.in_flight = in_flight
        self.budget = budget

    def prepare(self, path, **evidence):
        return self.intents.create(path, **evidence)

    def remaining_budget(self):
        """Read the existing ledger; this is advisory, not a reservation."""
        return self.budget.snapshot()["remaining"] if self.budget is not None else None

    def check_budget(self, count=1):
        if self.budget is not None:
            self.budget.ensure_available(count)

    def reserve_budget(self, path):
        if self.budget is not None:
            self.budget.reserve(path, self.intents.load(path))

    def mark_outcome_unknown(self, path):
        """A failed deferred reader must not make a possible POST replayable."""
        if self.intents.load(path).status != "POSTING":
            return False
        self.intents.transition(path, expected_status="POSTING", status="OUTCOME_UNKNOWN")
        return True

    def submit(self, path, *, response_path, deferred=False):
        """A persisted request is the only source of transport arguments."""
        intent = self.intents.load(path)
        record = intent.snapshot
        if intent.status not in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            raise ValueError("simulation intent is not proven unsubmitted")
        if self.stop_token is not None and self.stop_token.exists():
            if intent.status == "PREPARED":
                self.intents.transition(
                    path, expected_status="PREPARED", status="STOPPED_BEFORE_SUBMISSION"
                )
            raise SimulationStopped("stop flag is set; no new simulation posted")
        request = record["request"]
        native = "selection" in request
        if native and deferred:
            raise ValueError(
                "native Super submissions do not use the Regular expression queue"
            )
        command = (
            "simulate_super"
            if native
            else "enqueue_regular_batch"
            if deferred
            else "simulate_batch"
        )
        # Resolve output ownership before declaring that a POST may occur.
        response_path = self.intents.resolve(response_path)
        if response_path.parent != self.intents.resolve(path).parent:
            raise ValueError("simulation response must be next to its intent")
        if self.budget is not None:
            self.budget.reserve(path, intent)
        if self.in_flight is not None:
            self.in_flight.register(path, "simulation")
        self.intents.transition(path, expected_status=intent.status, status="POSTING")
        logger.info("Simulation 已预登记并进入 POSTING batch_id=%s label=%s operation=%s",
                    record["batch_id"], request.get("label", record["workflow"]), command)
        started = time.monotonic()
        expression_count = 1 if native else len(request.get("variants", []))
        write_pipeline_progress("回测已预登记，进入提交阶段", phase="simulation_posting",
                                workflow=record["workflow"], metrics={"expressions": expression_count,
                                    "intent_wait_ms": elapsed_since_intent_state(record, "PREPARED")})
        try:
            gateway = PlatformCasePort(self.gateway, CaseBinding(
                record["metadata"]["runner"]["case_key"], record["metadata"]["runner"]["run_id"]))
            result = gateway.call(
                command,
                batch_id=record["batch_id"],
                settings=record["settings"],
                **request,
            )
            raw = json.dumps(result, ensure_ascii=False, sort_keys=True, default=str)
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            atomic_write_json(response_path, result)
            if not deferred:
                self.intents.transition(
                    path,
                    expected_status="POSTING",
                    status="RESPONSE_RECEIVED",
                    response_ref=str(response_path),
                    response_sha256=digest,
                )
            logger.info("Simulation 响应已保存 batch_id=%s deferred=%s",
                        record["batch_id"], deferred)
            write_pipeline_progress(
                "回测派发响应已保存" if deferred else "回测响应已保存",
                phase="simulation_dispatch_ack" if deferred else "simulation_response_received",
                workflow=record["workflow"], metrics={"expressions": expression_count,
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 3)})
            return SimulationResponse(raw, response_path, digest)
        except BaseException as exc:
            logger.error("Simulation 响应未确认 batch_id=%s error=%s",
                         record["batch_id"], failure_detail(exc))
            try:
                if self.mark_outcome_unknown(path):
                    write_pipeline_progress("回测提交结果待恢复", phase="simulation_outcome_unknown",
                                            workflow=record["workflow"], metrics={"expressions": expression_count})
            except Exception as checkpoint_error:
                exc.add_note(
                    "submission remains unresolved: " + type(checkpoint_error).__name__
                )
            raise

    def accept_readback(
        self, path, response, *, receipt_path, expected_count=1, source_alpha_id=None
    ):
        record = self.intents.load(path).snapshot
        if (
            not isinstance(response, SimulationResponse)
            or record["status"] != "RESPONSE_RECEIVED"
            or record.get("response_ref") != str(response.response_ref)
            or record.get("response_sha256") != response.response_sha256
        ):
            raise SimulationReadbackError(
                "response does not belong to the recorded simulation intent"
            )
        persisted = json.loads(
            LocalFileSystem.path(self.intents.resolve(response.response_ref)).read_text(encoding="utf-8")
        )
        persisted_raw = json.dumps(
            persisted, ensure_ascii=False, sort_keys=True, default=str
        )
        if (
            hashlib.sha256(persisted_raw.encode("utf-8")).hexdigest()
            != response.response_sha256
            or persisted_raw != response.result_json
        ):
            raise SimulationReadbackError(
                "recorded simulation response changed before readback"
            )
        rows = (
            response.result.get("results")
            if isinstance(response.result, dict)
            else None
        )
        valid = (
            isinstance(rows, list)
            and len(rows) == expected_count
            and all(
                valid_single_readback([row], source_alpha_id=source_alpha_id)
                for row in rows
            )
            and len({row["alpha_id"] for row in rows}) == expected_count
        )
        # A job finishing out of order cannot satisfy a different group's intent.
        if valid and record["workflow"] == "diagnostic":
            valid = [row.get("expression") for row in rows] == [
                variant["expression"] for variant in record["request"]["variants"]
            ]
        if not valid:
            self.intents.transition(
                path, expected_status="RESPONSE_RECEIVED", status="OUTCOME_UNKNOWN"
            )
            logger.warning("Simulation 读回不完整 batch_id=%s expected_count=%s",
                           record["batch_id"], expected_count)
            write_pipeline_progress("回测读回证据不完整", phase="simulation_outcome_unknown",
                                    workflow=record["workflow"], metrics={"expressions": expected_count})
            raise SimulationReadbackError("simulation readback is incomplete")
        receipt_path = self.intents.resolve(receipt_path)
        if receipt_path.parent != self.intents.resolve(path).parent:
            raise ValueError("simulation receipt must be next to its intent")
        atomic_write_json(receipt_path, rows[0] if expected_count == 1 else rows)
        self.intents.transition(
            path,
            expected_status="RESPONSE_RECEIVED",
            status="READ_BACK",
            receipt_ref=str(receipt_path),
            alpha_ids=[row["alpha_id"] for row in rows],
        )
        if self.in_flight is not None:
            self.in_flight.settle(path)
        logger.info("Simulation 读回已核验 batch_id=%s label=%s count=%s", record["batch_id"],
                    record["request"].get("label", record["workflow"]), expected_count)
        write_pipeline_progress("回测读回证据已核验", phase="simulation_readback_verified",
                                workflow=record["workflow"], metrics={"expressions": expected_count,
                                    "elapsed_ms": elapsed_since_intent_state(record, "POSTING"),
                                    "response_wait_ms": elapsed_since_intent_state(record, "RESPONSE_RECEIVED")})
        return SimulationReadback(
            json.dumps(rows, ensure_ascii=False, allow_nan=False), receipt_path
        )

    def record_response(self, path, result, *, response_path):
        """Persist a collected response for this existing operation; never POST."""
        record = self.intents.load(path).snapshot
        status = record["status"]
        if status not in {"POSTING", "OUTCOME_UNKNOWN"}:
            raise ValueError("simulation is not awaiting a platform response")
        response_path = self.intents.resolve(response_path)
        if response_path.parent != self.intents.resolve(path).parent:
            raise ValueError("simulation response must be next to its intent")
        raw = json.dumps(
            result, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        atomic_write_json(response_path, result)
        self.intents.transition(
            path,
            expected_status=status,
            status="RESPONSE_RECEIVED",
            response_ref=str(response_path),
            response_sha256=digest,
        )
        logger.info("Simulation 已保存收集响应 batch_id=%s", record["batch_id"])
        return SimulationResponse(raw, response_path, digest)

    def reconcile(
        self,
        path,
        *,
        response_path,
        receipt_path,
        expected_count=1,
        source_alpha_id=None,
        deferred=False,
        handle_path=None,
        allow_submit=False,
    ):
        if self.in_flight is not None:
            self.in_flight.register(path, "simulation")
        record = self.intents.load(path).snapshot
        status = record["status"]
        if status == "READ_BACK":
            return self.receipts.readback(
                path, expected_count=expected_count, source_alpha_id=source_alpha_id
            )
        if status == "RESPONSE_RECEIVED":
            response = self.receipts.response(path)
            try:
                return response, self.accept_readback(
                    path,
                    response,
                    receipt_path=receipt_path,
                    expected_count=expected_count,
                    source_alpha_id=source_alpha_id,
                )
            except SimulationReadbackError:
                status = self.intents.load(path).status
                if status != "OUTCOME_UNKNOWN":
                    raise
        if status not in {"POSTING", "OUTCOME_UNKNOWN"}:
            raise ValueError(
                "simulation intent is not recoverable without a new authorized submission"
            )
        if deferred:
            return self.enqueue_recovery(path, handle_path=handle_path, allow_submit=allow_submit), None
        runner = record["metadata"].get("runner")
        if not isinstance(runner, dict) or set(runner) != {
            "case_key",
            "run_id",
            "batch_id",
            "label",
        }:
            raise SimulationReadbackError(
                "simulation intent lacks its original runner identity"
            )
        gateway = PlatformCasePort(self.gateway, CaseBinding(runner["case_key"], runner["run_id"]))
        result = gateway.call("resume_simulation_batch", **runner)
        response = self.record_response(path, result, response_path=response_path)
        receipt = self.accept_readback(
            path,
            response,
            receipt_path=receipt_path,
            expected_count=expected_count,
            source_alpha_id=source_alpha_id,
        )
        return response, receipt

    def enqueue_recovery(self, path, *, handle_path, allow_submit=False):
        """Restore the original reader or proven-unsubmitted request, without reserving again."""
        record = self.intents.load(path).snapshot
        if record["status"] not in {"POSTING", "OUTCOME_UNKNOWN"} or "selection" in record["request"]:
            raise ValueError("asynchronous recovery requires an unsettled Regular intent")
        if type(allow_submit) is not bool:
            raise ValueError("allow_submit must be a boolean")
        if allow_submit and self.stop_token is not None and self.stop_token.exists():
            raise SimulationStopped("stop flag is set; no new simulation posted")
        runner = record["metadata"].get("runner")
        if not isinstance(runner, dict) or set(runner) != {"case_key", "run_id", "batch_id", "label"}:
            raise SimulationReadbackError("simulation intent lacks its original runner identity")
        handle_path = self.intents.resolve(handle_path)
        if handle_path.parent != self.intents.resolve(path).parent:
            raise ValueError("simulation handle must be next to its intent")
        gateway = PlatformCasePort(self.gateway, CaseBinding(runner["case_key"], runner["run_id"]))
        result = gateway.call("enqueue_simulation_resume", **runner, allow_submit=allow_submit)
        if not isinstance(result, dict) or result.get("status") not in {"SUBMITTED", "UNSUBMITTED"}:
            raise SimulationReadbackError("simulation recovery handle is unavailable")
        raw = json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False)
        atomic_write_json(handle_path, result)
        # The handle is not a simulation result. Keep the existing intent status.
        return SimulationResponse(raw, handle_path, hashlib.sha256(raw.encode("utf-8")).hexdigest())
