"""Verify saved scope decisions made before a batch directory exists."""
import hashlib

from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.evidence import check_trusted_path, read_trusted_json
from alpha_research.integrations.model.sessions import index_path, merge_index
from alpha_research.state.fingerprint import canonical_json_bytes
from alpha_research.state.sealed import is_sealed_state


class UnboundCallVerifier:
    def __init__(self, journal):
        self.journal = journal

    def batch_owner(self, research_id, record):
        session_id = record.get("session_id")
        path = index_path(self.journal.logs_root, session_id)
        if record.get("batch_ref") != f"session:{session_id}":
            raise ModelError("unbound model call has a different session owner")
        try:
            index = read_trusted_json(path, label="session index")
        except FileNotFoundError:
            return None
        merge_index(index, session_id, research_id, record["batch_ref"], [])
        owners = [row["batch_ref"] for row in index["batches"]
                  if record["call_id"] in row["call_ids"]]
        return check_trusted_path(owners[0], label="call owner") if owners else None

    def verify(self, research_id, record, *, task, role, backend, route_sha):
        context_path, response_path, _ = self.journal.call_paths(record["call_id"])
        if (record.get("research_id") != research_id or record.get("task") != task
                or record.get("agent_role") != role or record.get("agent_backend") != backend
                or record.get("route_sha256") != route_sha
                or record.get("context_ref") != str(context_path)
                or record.get("response_ref") != str(response_path)
                or record.get("provider") != "codex_cli" or record.get("status") not in {"ok", "in_flight"}):
            raise ModelError("saved unbound model call identity is unverified")
        context = read_trusted_json(context_path, label="original model context")
        payload = read_trusted_json(response_path, label="original model response")
        if (not isinstance(context, dict)
                or hashlib.sha256(canonical_json_bytes(context)).hexdigest() != record.get("context_sha256")
                or not isinstance(payload, dict) or not is_sealed_state(payload)
                or payload.get("status") != "ok" or not isinstance(payload.get("result"), dict)):
            raise ModelError("saved unbound model response checksum or status is unverified")
        if record["status"] == "in_flight":
            if any(record.get(key) is not None for key in (
                    "response_sha256", "token_in", "token_out", "codex_thread_id")):
                raise ModelError("in-flight unbound model audit contains terminal evidence")
        elif hashlib.sha256(canonical_json_bytes(payload)).hexdigest() != record.get("response_sha256"):
            raise ModelError("saved unbound model response checksum differs from its audit")
        evidence = payload.get("usage_evidence")
        if (not isinstance(evidence, dict) or evidence.get("call_id") != record["call_id"]
                or not isinstance(evidence.get("thread_id"), str)
                or (record["status"] == "ok" and evidence["thread_id"] != record.get("codex_thread_id"))):
            raise ModelError("saved unbound model usage ownership is unverified")
        for key, counter_key in (("token_in", "input_tokens"), ("token_out", "output_tokens")):
            if (type(payload.get(key)) is not int or payload[key] < 0
                    or (record["status"] == "ok" and payload[key] != record.get(key))
                    or payload[key] != (evidence.get("delta") or {}).get(counter_key)):
                raise ModelError("saved unbound model usage differs from its audit")
        return payload
