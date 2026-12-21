"""Record, settle and recover explicitly identified model invocations."""

from alpha_research.agents.decisions import (
    DecisionIdentity,
    DecisionRequest,
    DecisionResult,
)
from alpha_research.agents.model_contracts import (
    InvocationLifecycle,
    ModelError,
    ProviderResponse,
    ProviderReceipt,
)
import hashlib
from contextlib import ExitStack
from dataclasses import replace
from alpha_research.agents.parallel_calls import CampaignCalls, decision_lane
import re
from threading import RLock
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from alpha_research.progress import write_progress, write_pipeline_progress
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)
from alpha_research.state.fingerprint import canonical_json_bytes as _json_bytes
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.integrations.model.evidence import check_trusted_path
from alpha_research.integrations.model.evidence import read_trusted_json
from alpha_research.integrations.model.sessions import index_path as _session_index_path
from alpha_research.integrations.model.sessions import merge_index
from alpha_research.integrations.model.replay import replay_batch_call
from alpha_research.integrations.model.prompts import TASK_INSTRUCTIONS, task_instruction
from alpha_research.integrations.model.prompts import KNOWLEDGE_POLICY
from alpha_research.integrations.model.prompt_layout import PROMPT_LAYOUT_VERSION


def _progress_label(task, context, identity):
    label = task if task in TASK_INSTRUCTIONS else "research"
    if task == "analyze_field_semantics":
        dataset = identity.campaign_dataset_id
        if isinstance(dataset, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", dataset):
            label += f" · {dataset}"
        index = context.get("round_index")
        if type(index) is int and 0 <= index < 10**6:
            label += f" · 第 {index + 1} 包"
    return label


class ModelInvocationService:
    """Record each model input/output and append a hash-indexed audit line."""

    def __init__(self, model, *, journal, lifecycle: InvocationLifecycle, budget=None, in_flight=None):
        self.model = model
        # Serialize this service's append/settlement operations. Identity is
        # an immutable request value, never shared mutable session state.
        self._call_lock = RLock()
        self.parallel = CampaignCalls()
        self.state_root = journal.logs_root.parent
        self.journal = journal
        self.lifecycle = lifecycle
        self.budget = budget
        self.in_flight = in_flight

    def calls_for(self, identity):
        """Snapshot membership without racing an audit or session-index replace."""
        with self._call_lock:
            return self.journal.calls_for(identity)

    def attach_batch(self, identity, batch_dir):
        """Explicitly attach this session's unbound evidence to one batch."""
        bound = identity.for_batch(batch_dir)
        try:
            with self._call_lock:
                with SingleWriterLock(self._batch_call_lock_path(bound.batch_dir)):
                    self.journal.attach_session(identity, bound.batch_dir)
        except WriterLockError as exc:
            raise ModelError("another model call is active for this batch") from exc
        return bound

    @staticmethod
    def _batch_call_lock_path(batch_dir):
        return Path(batch_dir) / "model_call.invoke.lock"

    def _research_call_lock_path(self, research_id):
        digest = hashlib.sha256(research_id.encode("utf-8")).hexdigest()
        return self.state_root / "logs" / "model_research" / (digest + ".invoke.lock")

    @staticmethod
    def _usage(receipt):
        usage = receipt.usage if isinstance(receipt, ProviderReceipt) else None
        if not isinstance(usage, dict):
            return None, None
        prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
        completion = usage.get("completion_tokens", usage.get("output_tokens"))
        return (
            prompt
            if isinstance(prompt, int) and not isinstance(prompt, bool)
            else None,
            completion
            if isinstance(completion, int) and not isinstance(completion, bool)
            else None,
        )

    def usage_status(self, research_id):
        if self.budget is None:
            raise ModelError("recorded usage requires the governed model ledger")
        return self.budget.status(research_id)

    def invoke(self, request, *, replay_only=False):
        if not isinstance(request, DecisionRequest):
            raise ModelError("recorded invocation requires an explicit DecisionRequest")
        identity = request.identity
        waiting_since = time.monotonic()
        try:
            lane = decision_lane(request)
            with self.parallel.admit(identity.research_id, lane), self._call_lock, ExitStack() as locks:
                owner = identity.research_id if lane else None
                locks.enter_context(self.parallel.lease(
                    self._research_call_lock_path(identity.research_id), owner))
                if identity.batch_dir is not None:
                    locks.enter_context(self.parallel.lease(
                        self._batch_call_lock_path(identity.batch_dir), identity if lane else None))
                logger.debug("model_queue wait_ms=%.3f",
                             (time.monotonic() - waiting_since) * 1000)
                return self._execute_model_call(request, replay_only=replay_only)
        except WriterLockError as exc:
            raise ModelError(
                "another model call is active for this research or batch"
            ) from exc

    def _call_route(self, task, context=None):
        route_for = getattr(self.model, "route_for", None)
        if callable(route_for):
            binding = route_for(task)
            config = binding.backend
            selected_role = binding.role
            selected_backend = binding.backend_name
        else:
            config = self.model.config
            selected_role = None
            selected_backend = None
        route_sha = None
        if selected_role is not None:
            identity = {
                "task": task,
                "role": selected_role,
                "backend_name": selected_backend,
                "backend": config,
                "instruction": task_instruction(task, context),
                "knowledge_policy": KNOWLEDGE_POLICY,
                **({"prompt_layout": PROMPT_LAYOUT_VERSION} if config.get("provider") in
                   ("codex_cli", "claude_cli", "openai_sdk", "antigravity_sdk") else {}),
            }
            route_sha = hashlib.sha256(_json_bytes(identity)).hexdigest()
        backend_digest = hashlib.sha256(_json_bytes(config)).hexdigest()
        return config, selected_role, selected_backend, route_sha, backend_digest

    def route_fingerprint(self, task):
        """Public read-only identity for cache dependencies, including prompt rules."""
        _, _, _, route_sha, backend_digest = self._call_route(task)
        return hashlib.sha256(_json_bytes({
            "task": task, "route_sha256": route_sha, "backend_sha256": backend_digest,
            "instruction": task_instruction(task),
            "knowledge_policy": KNOWLEDGE_POLICY, "prompt_layout": PROMPT_LAYOUT_VERSION,
        })).hexdigest()

    def provider_for(self, task):
        """Resolve the selected transport without constructing it or exposing settings."""
        config, *_ = self._call_route(task)
        return config.get("provider")

    def reconcile_saved_call(self, research_id, call_id):
        """Reconcile one successful journaled response without dispatching a model."""
        report, _ = self._reconcile_saved_call(research_id, call_id)
        return report

    def replay_saved_decision(self, research_id, call_id, *, batch_dir, task, context):
        """Recover the exact saved decision for a verified workflow input."""
        _, decision = self._reconcile_saved_call(
            research_id, call_id, expected=(batch_dir, task, context)
        )
        return decision

    def _reconcile_saved_call(self, research_id, call_id, *, expected=None):
        if (
            self.budget is None
            or not isinstance(research_id, str)
            or not research_id.strip()
            or not isinstance(call_id, str)
            or not re.fullmatch(r"[0-9a-f]{32}", call_id)
        ):
            raise ModelError(
                "saved call reconciliation requires a Research ID and Call ID"
            )
        lock_path = check_trusted_path(
            self._research_call_lock_path(research_id), label="research invocation lock"
        )
        with self._call_lock, SingleWriterLock(lock_path):
            paths = self.journal.call_paths(call_id)
            record = read_trusted_json(paths[2], label="global audit")
            if (
                not isinstance(record, dict)
                or record.get("call_id") != call_id
                or record.get("research_id") != research_id
                or not isinstance(record.get("task"), str)
                or not isinstance(record.get("batch_ref"), str)
            ):
                raise ModelError("saved call audit identity mismatch")
            if record["batch_ref"].startswith("session:"):
                batch = self.lifecycle.unbound_owner(research_id, record)
                if batch is None:
                    if expected is not None:
                        raise ModelError("saved unbound call does not belong to the requested batch")
                    return self._reconcile_unbound_call_locked(research_id, record)
            else:
                batch = check_trusted_path(record["batch_ref"], label="call owner")
            if not batch.is_relative_to(self.state_root.parent) or not batch.is_dir():
                raise ModelError(
                    "saved call owner is outside the research workspace or missing"
                )
            lock_path = check_trusted_path(
                self._batch_call_lock_path(batch), label="batch invocation lock"
            )
            with SingleWriterLock(lock_path):
                if expected is not None:
                    batch_dir, task, context = expected
                    stored = read_trusted_json(paths[0], label="global context")
                    if (
                        batch != batch_dir
                        or record["task"] != task
                        or not isinstance(stored, dict)
                        or not isinstance(stored.pop("knowledge_pack", None), dict)
                        or _json_bytes(stored) != _json_bytes(context)
                    ):
                        raise ModelError(
                            "saved model decision does not match the workflow input"
                        )
                return self._reconcile_saved_call_locked(
                    research_id, record, batch, paths
                )

    def _saved_route(self, record):
        """Resolve the original prompt version before verifying its exact route."""
        context_path, _, _ = self.journal.call_paths(record["call_id"])
        try:
            context = read_trusted_json(context_path, label="global context")
        except (OSError, ValueError) as exc:
            raise ModelError("recorded model input is unreadable; replay blocked") from exc
        if not isinstance(context, dict):
            raise ModelError("recorded model input is unreadable; replay blocked")
        return self._call_route(record["task"], context)

    def _reconcile_unbound_call_locked(self, research_id, record):
        task, call_id = record["task"], record["call_id"]
        _, role, backend, route_sha, backend_digest = self._saved_route(record)
        # The provider lifecycle verifies its original counter/binding before
        # changing the general budget; the research lock is still held.
        payload = self.lifecycle.verify_unbound(
            research_id, record, task=task, role=role, backend=backend, route_sha=route_sha
        )
        self.budget.reconcile_verified_response(research_id, call_id, task=task,
            role=role, backend=backend, backend_sha256=backend_digest, success=True,
            token_in=payload["token_in"], token_out=payload["token_out"],
            publish_evidence=lambda: self.journal.recover_unbound_audit(record, payload))
        self.lifecycle.acknowledge(research_id, role, call_id, payload)
        return ({"call_id": call_id, "task": task, "batch_ref": record["batch_ref"],
                 "budget": self.budget.status(research_id)},
                DecisionResult.create(DecisionIdentity.create(record["session_id"],
                    research_id=research_id), call_id, payload["result"], replayed=True))

    def _reconcile_saved_call_locked(self, research_id, record, batch, paths):
        session_id, call_id, task = (
            record["session_id"],
            record["call_id"],
            record["task"],
        )
        try:
            index = read_trusted_json(
                _session_index_path(self.journal.logs_root, session_id),
                label="session index",
            )
        except (OSError, ValueError) as exc:
            raise ModelError("saved call session index missing or unreadable") from exc
        # Validate the complete index and reject a missing or different owner.
        merge_index(index, session_id, research_id, str(batch), [])
        if not index or not any(
            row["batch_ref"] == str(batch) and call_id in row["call_ids"]
            for row in index["batches"]
        ):
            raise ModelError("saved call session index does not identify its owner")
        _, role, backend, route_sha, backend_digest = self._saved_route(record)
        if record.get("agent_role") != role or record.get("agent_backend") != backend:
            raise ModelError(
                "saved call audit role or backend differs from current configuration"
            )

        def publish_evidence():
            self.journal.sync_batch_calls(
                [(record, *paths)],
                batch_dir=batch,
                session_id=session_id,
                research_id=research_id,
            )

        def settle(verified_call_id, payload):
            self.budget.reconcile_verified_response(
                research_id,
                verified_call_id,
                task=task,
                role=role,
                backend=backend,
                backend_sha256=backend_digest,
                success=True,
                token_in=payload.get("token_in"),
                token_out=payload.get("token_out"),
                publish_evidence=publish_evidence,
            )
            self.lifecycle.acknowledge(research_id, role, verified_call_id, payload)

        replay = replay_batch_call(
            batch,
            task,
            record.get("context_sha256"),
            route_sha,
            calls_root=self.journal.calls_root,
            append_event=self.journal.append_event,
            on_verified=settle,
            expected_research_id=research_id,
            expected_call_id=call_id,
        )
        if replay is None:
            raise ModelError("saved call is absent from its owner's manifest")
        return (
            {
                "call_id": call_id,
                "task": task,
                "batch_ref": str(batch),
                "budget": self.budget.status(research_id),
            },
            DecisionResult.create(
                DecisionIdentity.create(
                    session_id, research_id=research_id, batch_dir=batch
                ),
                call_id,
                replay,
                replayed=True,
            ),
        )

    def _execute_model_call(self, request, *, replay_only=False):
        identity = request.identity
        task, context, knowledge_pack_ref = (
            request.task,
            request.context,
            request.knowledge_pack_ref,
        )
        call_id = uuid4().hex
        context_sha = hashlib.sha256(_json_bytes(context)).hexdigest()
        config, selected_role, selected_backend, route_sha, backend_digest = (
            self._call_route(task, context)
        )

        replayed_call = []

        def reconcile_verified(recovered_call_id, payload):
            replayed_call.append(recovered_call_id)
            if self.budget is not None:
                self.budget.reconcile_verified_response(
                    identity.research_id,
                    recovered_call_id,
                    task=task,
                    role=selected_role,
                    backend=selected_backend,
                    backend_sha256=backend_digest,
                    success=(payload["status"] == "ok"),
                    token_in=payload.get("token_in"),
                    token_out=payload.get("token_out"),
                )
            self.lifecycle.acknowledge(identity.research_id, selected_role, recovered_call_id, payload)

        replay = replay_batch_call(
            identity.batch_dir,
            task,
            context_sha,
            route_sha,
            calls_root=self.journal.calls_root,
            append_event=self.journal.append_event,
            on_verified=reconcile_verified,
            expected_research_id=identity.research_id,
        )
        if replay is not None:
            logger.info("复用已验证模型决策 role=%s backend=%s", selected_role, selected_backend)
            audit = read_trusted_json(
                self.journal.call_paths(replayed_call[0])[2], label="global audit"
            )
            recovered_identity = DecisionIdentity.create(
                audit["session_id"],
                research_id=audit["research_id"],
                batch_dir=identity.batch_dir,
            )
            return DecisionResult.create(
                recovered_identity, replayed_call[0], replay, replayed=True
            )
        if replay_only:
            raise ModelError("verified response required for this previously attempted decision")
        if self.budget is not None:
            dataset_id = identity.campaign_dataset_id
            if dataset_id and context.get("dataset_id") not in (None, dataset_id):
                raise ModelError("model decision Dataset differs from the current Campaign item")
            with self.parallel.reserving(request):
                self.budget.reserve(
                    identity.research_id,
                    call_id,
                    task=task,
                    role=selected_role,
                    backend=selected_backend,
                    backend_sha256=backend_digest,
                    **({"dataset_id": dataset_id} if dataset_id else {}),
                )
        global_context, global_response, global_record = self.journal.call_paths(
            call_id
        )
        if self.in_flight is not None:
            self.in_flight.register(global_record, "model")
        record = {
            "ts": datetime.now().astimezone().isoformat(),
            "call_id": call_id,
            "session_id": identity.session_id,
            "research_id": identity.research_id,
            "batch_ref": str(identity.batch_dir)
            if identity.batch_dir
            else f"session:{identity.session_id}",
            "task": task,
            "context_sha256": context_sha,
            "context_ref": str(global_context),
            "knowledge_pack_ref": knowledge_pack_ref,
            "response_sha256": None,
            "response_ref": str(global_response),
            "token_in": None,
            "token_out": None,
            "latency_ms": None,
            "provider": config.get("provider"),
            "model": config.get("model"),
            "agent_role": selected_role,
            "agent_backend": selected_backend,
            "route_sha256": route_sha,
            "status": "in_flight",
        }
        lane = decision_lane(request)
        if lane:
            record.update(campaign_dataset_id=identity.campaign_dataset_id, provider_lane=lane)
        paths = self.journal.persist_intent(
            record,
            context,
            batch_dir=identity.batch_dir,
            session_id=identity.session_id,
        )
        started = time.perf_counter()
        response_payload = None
        error = None
        receipt = None
        task_label = _progress_label(task, context, identity)
        logger.info("模型调用开始 role=%s backend=%s model=%s call_id=%s task=%s",
                    selected_role, selected_backend, config.get("model"), call_id, task_label)
        write_progress(f"正在请求模型决策 · {task_label}")
        try:
            provider_request = self.lifecycle.request(
                config, task, context, research_id=identity.research_id,
                role=selected_role, call_id=call_id,
            )
            if lane:
                provider_request = replace(provider_request, independent=True)
            with self.parallel.provider_wait(self._call_lock, request, call_id):
                provider_response = self.model.complete(provider_request)
            if not isinstance(provider_response, ProviderResponse):
                raise ModelError("provider returned no invocation response")
            receipt = provider_response.receipt
            result = provider_response.decision
            token_in, token_out = self._usage(receipt)
            response_payload = {
                "status": "ok",
                "result": result,
                "token_in": token_in,
                "token_out": token_out,
            }
            return_value = result
        except Exception as exc:
            if isinstance(exc, ModelError) and isinstance(exc.receipt, ProviderReceipt):
                receipt = exc.receipt
            token_in, token_out = self._usage(receipt)
            response_payload = {
                "status": "error",
                "error_type": type(exc).__name__,
                "error": str(exc),
                "token_in": token_in,
                "token_out": token_out,
            }
            service_text = receipt.response_text if receipt is not None else None
            if isinstance(service_text, str):
                response_payload["service_text"] = service_text[:10000]
            error = exc
            return_value = None
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        usage_evidence = self.lifecycle.usage_evidence(receipt)
        if usage_evidence is not None:
            response_payload["usage_evidence"] = usage_evidence
        cache_metrics = self.lifecycle.cache_metrics(receipt, config=config)
        if cache_metrics:
            response_payload["cache_metrics"] = cache_metrics
        request_metadata = receipt.request_metadata if receipt is not None else None
        if isinstance(request_metadata, dict):
            response_payload["request_metadata"] = request_metadata
        model_metrics = {"elapsed_ms": latency_ms, "token_in": token_in, "token_out": token_out,
                         **cache_metrics}
        if isinstance(request_metadata, dict):
            model_metrics["prompt_bytes"] = request_metadata.get("prompt_bytes")
        self.journal.persist_outcome(
            record,
            response_payload,
            paths,
            batch_dir=identity.batch_dir,
            session_id=identity.session_id,
            token_in=token_in,
            token_out=token_out,
            latency_ms=latency_ms,
            actual_model=receipt.model if receipt is not None else None,
            thread_id=receipt.thread_id if receipt is not None else None,
        )
        if self.budget is not None:
            self.budget.settle(
                identity.research_id,
                call_id,
                success=(error is None),
                token_in=token_in,
                token_out=token_out,
            )
        self.lifecycle.acknowledge(identity.research_id, selected_role, call_id, response_payload)
        if self.in_flight is not None:
            self.in_flight.settle(global_record)
        if error is not None:
            detail = ""
            if isinstance(error, ModelError):
                error.call_id = call_id
                detail = " · " + error.safe_detail()
            logger.error("模型调用失败 role=%s backend=%s call_id=%s elapsed_ms=%s error=%s task=%s%s",
                         selected_role, selected_backend, call_id, latency_ms, failure_detail(error),
                         task_label, detail)
            write_pipeline_progress(f"模型调用失败 · {task_label}{detail}", phase="model_failed",
                                    metrics=model_metrics)
            raise error
        logger.info("模型调用完成 role=%s backend=%s call_id=%s elapsed_ms=%s token_in=%s token_out=%s",
                    selected_role, selected_backend, call_id, latency_ms, token_in, token_out)
        write_pipeline_progress(f"模型已返回 · {task_label}", phase="model_completed",
                                metrics=model_metrics)
        return DecisionResult.create(identity, call_id, return_value)
