"""Explicit provider-free correction of legacy Codex cumulative usage."""
import hashlib
import json
import os
from pathlib import Path

from alpha_research.agents.governance import ModelCallLedger
from alpha_research.integrations.model.evidence import read_trusted_json, check_trusted_path
from alpha_research.integrations.model.journal import ModelCallJournal
from alpha_research.integrations.model.replay import replay_batch_call
from alpha_research.integrations.model.sessions import index_path, merge_index
from alpha_research.integrations.model.providers.codex_usage import CodexUsageJournal
from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json
from alpha_research.state.sealed import is_sealed_state
from alpha_research.state.writer_lock import SingleWriterLock


class ModelUsageCorrectionService:
    def __init__(self, state_root, policy):
        self.root = LocalFileSystem.resolve(state_root)
        self.budget = ModelCallLedger(self.root, policy)
        self.journal = ModelCallJournal(self.root)

    @staticmethod
    def _native_usage(path, thread_id):
        path = check_trusted_path(LocalFileSystem.resolve(path), label="native Codex usage")
        data = LocalFileSystem.path(path).read_bytes()
        rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
        sessions = [row.get("payload", {}).get("id") for row in rows if row.get("type") == "session_meta"]
        if sessions != [thread_id]:
            raise ValueError("native Codex usage belongs to another thread")
        events = []
        for row in rows:
            payload = row.get("payload", {})
            if row.get("type") != "event_msg" or payload.get("type") != "token_count":
                continue
            totals = (payload.get("info") or {}).get("total_token_usage")
            if totals is None:
                continue
            counts = CodexUsageJournal._counts(totals)
            if any(value is None for value in counts.values()):
                raise ValueError("native Codex usage is incomplete")
            if events and counts == events[-1]:
                continue
            if events and any(counts[key] < events[-1][key] for key in counts):
                raise ValueError("native Codex usage counter decreased")
            events.append(counts)
        if not events:
            raise ValueError("native Codex usage is unavailable")
        return {"source_ref": str(path), "source_sha256": hashlib.sha256(data).hexdigest(),
                "native_usage_events": events}

    def _thread_path(self, research_id, role, thread_id):
        namespace = research_id if role is None else f"{research_id}:role:{role}"
        key = hashlib.sha256(namespace.encode()).hexdigest()
        path = self.root / "codex_threads" / key / "thread.json"
        binding = read_trusted_json(path, label="Codex thread binding")
        if binding != {"status": "bound", "thread_id": thread_id}:
            raise ValueError("Codex research thread binding differs from usage evidence")
        return path

    def _batch_owner(self, research_id, record):
        session_id, call_id = record["session_id"], record["call_id"]
        index = read_trusted_json(index_path(self.journal.logs_root, session_id),
                                  label="original model session index")
        # Validate the complete index without changing its membership.
        merge_index(index, session_id, research_id, record["batch_ref"], [])
        owners = [row["batch_ref"] for row in index["batches"] if call_id in row["call_ids"]]
        if len(owners) != 1 or record["batch_ref"] not in {owners[0], f"session:{session_id}"}:
            raise ValueError("legacy Codex call has no unique batch owner")
        batch = check_trusted_path(LocalFileSystem.resolve(owners[0]), label="model call owner")
        if not batch.is_relative_to(self.root.parent) or not LocalFileSystem.path(batch).is_dir():
            raise ValueError("legacy Codex call owner is outside the research workspace or missing")
        return batch

    def reconcile(self, research_id, *, thread_id, batch_dir, rollout_path):
        """Verify original audits plus native observations, then add an overlay.

        No provider call, budget increase, research resume or response rewrite
        occurs. The same research invocation lock excludes concurrent calls.
        """
        key = hashlib.sha256(research_id.encode()).hexdigest()
        lock = self.root / "logs/model_research" / f"{key}.invoke.lock"
        with SingleWriterLock(lock):
            before = self.budget.status(research_id)
            state = self.budget.read(research_id)
            existing = [item for item in state.get("usage_corrections", [])
                        if item.get("thread_id") == thread_id]
            if existing:
                if len(existing) != 1:
                    raise ValueError("multiple usage corrections claim one Codex thread")
                correction = existing[0]
                self._seed(research_id, thread_id, correction)
                return {"correction_id": correction["correction_id"], "already_applied": True,
                        "before": before, "after": self.budget.status(research_id)}
            native = self._native_usage(rollout_path, thread_id)
            items, previous, event_index = [], {"token_in": 0, "token_out": 0}, -1
            owners = set()
            for call in state["calls"]:
                _, _, record_path = self.journal.call_paths(call["call_id"])
                record = read_trusted_json(record_path, label="original model audit")
                if record.get("codex_thread_id") != thread_id:
                    continue
                if (record.get("provider") != "codex_cli" or call["status"] != "OK"
                        or record.get("research_id") != research_id
                        or record.get("task") != call.get("task")
                        or record.get("agent_role") != call.get("role")
                        or record.get("agent_backend") != call.get("backend")):
                    raise ValueError("legacy Codex call ownership is unverified")
                owner = self._batch_owner(research_id, record)
                owners.add(owner)
                captured = []
                replay_batch_call(owner, record["task"],
                    record["context_sha256"], record.get("route_sha256"),
                    calls_root=self.journal.calls_root, append_event=self.journal.append_event,
                    on_verified=lambda call_id, payload: captured.append((call_id, payload)),
                    expected_research_id=research_id, expected_call_id=call["call_id"])
                if len(captured) != 1 or captured[0][0] != call["call_id"]:
                    raise ValueError("legacy Codex call has no unique verified response")
                payload = captured[0][1]
                reported = {name: call.get(name) for name in previous}
                if (payload.get("usage_evidence") is not None
                        or any(payload.get(name) != reported[name] for name in previous)
                        or any(type(value) is not int for value in reported.values())):
                    raise ValueError("legacy Codex usage differs from original response")
                observed = {"input_tokens": reported["token_in"], "output_tokens": reported["token_out"]}
                index = next((i for i in range(event_index + 1, len(native["native_usage_events"]))
                              if native["native_usage_events"][i] == observed), None)
                if index is None:
                    raise ValueError("original model usage has no matching native event")
                event_index = index
                items.append({"call_id": call["call_id"], "role": call.get("role"),
                    "batch_ref": str(owner),
                    "backend_sha256": call.get("backend_sha256"),
                    "route_sha256": record.get("route_sha256"),
                    "record_sha256": fingerprint_json(record), "response_sha256": record["response_sha256"],
                    "reported": reported, "previous": previous,
                    "effective": {name: reported[name] - previous[name] for name in previous},
                    "native_event_index": index})
                previous = dict(reported)
            if (not items or event_index != len(native["native_usage_events"]) - 1
                    or len({(item["role"], item["backend_sha256"]) for item in items}) != 1
                    or LocalFileSystem.resolve(batch_dir) not in owners):
                raise ValueError("native usage is not fully bound to the selected model calls")
            correction = {"kind": "codex_cumulative_v1", "research_id": research_id,
                          "thread_id": thread_id, "ledger_sha256_before": (
                              state["pending_usage_correction"]["ledger_sha256_before"]
                              if state.get("pending_usage_correction") else state["state_sha256"]),
                          "calls": items, **native}
            correction["correction_id"] = fingerprint_json(correction)
            directory = self.root / "logs/model_usage_corrections"
            check_trusted_path(directory, label="usage correction archive")
            LocalFileSystem.path(directory).mkdir(parents=True, exist_ok=True)
            ledger_path, _ = self.budget._paths(research_id)
            original = LocalFileSystem.path(ledger_path).read_bytes()
            backup = directory / (correction["correction_id"] + ".original_ledger.json")
            check_trusted_path(backup, label="original budget archive")
            if LocalFileSystem.path(backup).exists():
                saved_bytes = LocalFileSystem.path(backup).read_bytes()
                saved = json.loads(saved_bytes)
                if (not is_sealed_state(saved)
                        or saved.get("state_sha256") != correction["ledger_sha256_before"]
                        or (not state.get("pending_usage_correction") and saved_bytes != original)):
                    raise ValueError("original model budget archive differs")
            else:
                if state.get("pending_usage_correction"):
                    raise ValueError("pending usage correction is missing its original ledger archive")
                with LocalFileSystem.path(backup).open("xb") as stream:
                    stream.write(original)
                    stream.flush()
                    os.fsync(stream.fileno())
            proof = directory / (correction["correction_id"] + ".json")
            check_trusted_path(proof, label="usage correction evidence")
            if LocalFileSystem.path(proof).exists():
                if read_trusted_json(proof, label="usage correction evidence") != correction:
                    raise ValueError("usage correction evidence already differs")
            else:
                atomic_write_json(proof, correction)
            self.budget.begin_usage_correction(research_id, correction)
            self._seed(research_id, thread_id, correction)
            self.budget.apply_usage_correction(research_id, correction)
            return {"correction_id": correction["correction_id"], "already_applied": False,
                    "evidence_ref": str(proof), "before": before,
                    "after": self.budget.status(research_id)}

    def _seed(self, research_id, thread_id, correction):
        last = correction["calls"][-1]
        path = self._thread_path(research_id, last["role"], thread_id)
        journal = CodexUsageJournal(path)
        with journal.lease():
            journal.import_baseline(thread_id, {"input_tokens": last["reported"]["token_in"],
                "output_tokens": last["reported"]["token_out"]}, correction_id=correction["correction_id"])
