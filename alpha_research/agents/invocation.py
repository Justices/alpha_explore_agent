"""Record, settle and recover explicitly identified model invocations."""

from alpha_research.agents.decisions import (
    DecisionIdentity,
    DecisionRequest,
    DecisionResult,
)
from alpha_research.agents.backend_validation import uses_codex_research_thread
from alpha_research.agents.model_contracts import (
    ProviderRequest,
    ProviderResponse,
    ProviderReceipt,
)
import hashlib
from contextlib import ExitStack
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
from alpha_research.integrations.model.errors import ModelError
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.integrations.model.evidence import check_trusted_path
from alpha_research.integrations.model.evidence import read_trusted_json
from alpha_research.integrations.model.sessions import index_path as _session_index_path
from alpha_research.integrations.model.sessions import merge_index
from alpha_research.integrations.model.replay import replay_batch_call
from alpha_research.integrations.model.providers.codex_usage import CodexUsageJournal
from alpha_research.integrations.model.unbound import UnboundCallVerifier
from alpha_research.integrations.model.prompts import TASK_INSTRUCTIONS
from alpha_research.integrations.model.prompts import KNOWLEDGE_POLICY
from alpha_research.integrations.model.prompt_layout import PROMPT_LAYOUT_VERSION
from alpha_research.integrations.model.usage_metrics import receipt_cache_metrics


class ModelInvocationService:
    """Record each model input/output and append a hash-indexed audit line."""

    def __init__(self, model, *, journal, budget=None, in_flight=None):
        self.model = model
        # Serialize this service's append/settlement operations. Identity is
        # an immutable request value, never shared mutable session state.
        self._call_lock = RLock()
        self.state_root = journal.logs_root.parent
        self.journal = journal
        self.budget = budget
        self.in_flight = in_flight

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

    def _thread_path(self, research_id, role):
        namespace = research_id if role is None else f"{research_id}:role:{role}"
        key = hashlib.sha256(namespace.encode("utf-8")).hexdigest()
        return self.state_root / "codex_threads" / key / "thread.json"

    def _acknowledge_usage(self, research_id, role, call_id, payload):
        evidence = payload.get("usage_evidence")
        if evidence is not None:
            CodexUsageJournal(self._thread_path(research_id, role)).acknowledge(call_id, evidence)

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

    def invoke(self, request):
        if not isinstance(request, DecisionRequest):
            raise ModelError("recorded invocation requires an explicit DecisionRequest")
        identity = request.identity
        waiting_since = time.monotonic()
        try:
            with self._call_lock, ExitStack() as locks:
                locks.enter_context(
                    SingleWriterLock(
                        self._research_call_lock_path(identity.research_id)
                    )
                )
                if identity.batch_dir is not None:
                    locks.enter_context(
                        SingleWriterLock(self._batch_call_lock_path(identity.batch_dir))
                    )
                logger.debug("model_queue wait_ms=%.3f",
                             (time.monotonic() - waiting_since) * 1000)
                return self._execute_model_call(request)
        except WriterLockError as exc:
            raise ModelError(
                "another model call is active for this research or batch"
            ) from exc

    def _call_route(self, task):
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
                "instruction": TASK_INSTRUCTIONS.get(
                    task, "Return one JSON object only."
                ),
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
            "instruction": TASK_INSTRUCTIONS.get(task, "Return one JSON object only."),
            "knowledge_policy": KNOWLEDGE_POLICY, "prompt_layout": PROMPT_LAYOUT_VERSION,
        })).hexdigest()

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
                verifier = UnboundCallVerifier(self.journal)
                batch = verifier.batch_owner(research_id, record)
                if batch is None:
                    if expected is not None:
                        raise ModelError("saved unbound call does not belong to the requested batch")
                    return self._reconcile_unbound_call_locked(research_id, record, verifier)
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

    def _reconcile_unbound_call_locked(self, research_id, record, verifier):
        task, call_id = record["task"], record["call_id"]
        _, role, backend, route_sha, backend_digest = self._call_route(task)
        payload = verifier.verify(research_id, record, task=task, role=role,
                                  backend=backend, route_sha=route_sha)
        # Validate the counter receipt before modifying the budget. The same
        # research lock excludes calls while the two ledgers are reconciled.
        thread_path = self._thread_path(research_id, role)
        binding = read_trusted_json(thread_path, label="Codex thread binding")
        if binding != {"status": "bound", "thread_id": payload["usage_evidence"]["thread_id"]}:
            raise ModelError("saved unbound response differs from its research thread")
        usage = CodexUsageJournal(thread_path)
        if usage.evidence(call_id) != payload["usage_evidence"]:
            raise ModelError("saved unbound response differs from its usage observation")
        self.budget.reconcile_verified_response(research_id, call_id, task=task,
            role=role, backend=backend, backend_sha256=backend_digest, success=True,
            token_in=payload["token_in"], token_out=payload["token_out"],
            publish_evidence=lambda: self.journal.recover_unbound_audit(record, payload))
        self._acknowledge_usage(research_id, role, call_id, payload)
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
        _, role, backend, route_sha, backend_digest = self._call_route(task)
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
            self._acknowledge_usage(research_id, role, verified_call_id, payload)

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

    def _execute_model_call(self, request):
        identity = request.identity
        task, context, knowledge_pack_ref = (
            request.task,
            request.context,
            request.knowledge_pack_ref,
        )
        call_id = uuid4().hex
        context_sha = hashlib.sha256(_json_bytes(context)).hexdigest()
        config, selected_role, selected_backend, route_sha, backend_digest = (
            self._call_route(task)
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
            self._acknowledge_usage(identity.research_id, selected_role, recovered_call_id, payload)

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
        if self.budget is not None:
            self.budget.reserve(
                identity.research_id,
                call_id,
                task=task,
                role=selected_role,
                backend=selected_backend,
                backend_sha256=backend_digest,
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
        task_label = task if task in TASK_INSTRUCTIONS else "research"
        logger.info("模型调用开始 role=%s backend=%s model=%s call_id=%s task=%s",
                    selected_role, selected_backend, config.get("model"), call_id, task_label)
        write_progress(f"正在请求模型决策 · {task_label}")
        try:
            if uses_codex_research_thread(config, task):
                # Stable research thread namespace; routed roles use independent
                # sessions to prevent context leakage.
                thread_path = self._thread_path(identity.research_id, selected_role)
                provider_response = self.model.complete(
                    ProviderRequest.create(task, context, thread_path=thread_path, call_id=call_id)
                )
            else:
                # Ephemeral Codex calls (including opted-in semantic calls) do
                # not create or advance the persistent research usage journal.
                provider_response = self.model.complete(
                    ProviderRequest.create(task, context)
                )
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
        if receipt is not None and isinstance(receipt.usage, dict):
            usage_evidence = receipt.usage.get("codex_usage")
            if isinstance(usage_evidence, dict):
                response_payload["usage_evidence"] = usage_evidence
        cache_metrics = receipt_cache_metrics(receipt.usage if receipt is not None else None,
                                              provider=config.get("provider"))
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
        self._acknowledge_usage(identity.research_id, selected_role, call_id, response_payload)
        if self.in_flight is not None:
            self.in_flight.settle(global_record)
        if error is not None:
            logger.error("模型调用失败 role=%s backend=%s call_id=%s elapsed_ms=%s error=%s",
                         selected_role, selected_backend, call_id, latency_ms, failure_detail(error))
            write_pipeline_progress(f"模型调用失败 · {task_label}", phase="model_failed",
                                    metrics=model_metrics)
            raise error
        logger.info("模型调用完成 role=%s backend=%s call_id=%s elapsed_ms=%s token_in=%s token_out=%s",
                    selected_role, selected_backend, call_id, latency_ms, token_in, token_out)
        write_pipeline_progress(f"模型已返回 · {task_label}", phase="model_completed",
                                metrics=model_metrics)
        return DecisionResult.create(identity, call_id, return_value)
