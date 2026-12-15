"""ResearchTagService owns its injected platform capabilities."""

from pathlib import Path
from alpha_research.qualification.gates import ra_correlation_check_state
from alpha_research.progress import write_progress
from alpha_research.simulation.tags import diagnostic_properties, research_tags
from alpha_research.state.store import atomic_write_json, file_sha256, read_json
from alpha_research.state.records import ResearchRecordStore
from alpha_research.integrations.brain.common import PlatformError, _component
from alpha_research.integrations.brain.runtime.evidence import read_platform_json


class ResearchTagService:
    def __init__(self, *, transport, identity, state_root):
        self.transport = transport
        self.identity = identity
        self.state_root = state_root
        self.root = state_root / "platform"

    def apply_completed(self, rows, request_digest):
        for row in rows:
            alpha_id = row["alpha_id"]
            try:
                plan_path = self.plan_path(alpha_id)
                plan = read_json(plan_path)
                if (
                    not isinstance(plan, dict)
                    or plan.get("request_sha256") != request_digest
                ):
                    continue
                receipt_path = plan_path.with_suffix(".receipt.json")
                receipt = read_json(receipt_path)
                if (
                    isinstance(receipt, dict)
                    and receipt.get("request_sha256") == request_digest
                    and receipt.get("status") in {"applied", "already_applied"}
                ):
                    continue
                result = self.apply({"alpha_id": alpha_id, "apply": True})
            except Exception as exc:
                write_progress(
                    f"回测已完成，Alpha {alpha_id} 标签待补 · {type(exc).__name__}"
                )
            else:
                write_progress(f"Alpha {alpha_id} 已核验回测标签 · {result['status']}")

    def plan_path(self, alpha_id):
        namespace = self.identity.namespace()
        if namespace is None:
            raise PlatformError("BRAIN account identity is required for tag plans")
        return self.root / "tag_plans" / namespace / f"{alpha_id}.json"

    def apply(self, params):
        alpha_id = _component(params.get("alpha_id"), "Alpha ID")
        plan_path = self.plan_path(alpha_id)
        plan = read_platform_json(plan_path)
        if not isinstance(plan, dict) or plan.get("alpha_id") != alpha_id:
            raise PlatformError("Alpha tag plan does not match the requested Alpha")
        request_path = Path(plan.get("request_ref", "")).resolve()
        if (
            not request_path.is_relative_to(self.root / "cases")
            or not request_path.is_file()
            or file_sha256(request_path) != plan.get("request_sha256")
        ):
            raise PlatformError("Alpha tag plan research evidence is unavailable")
        output = request_path.with_suffix("").with_suffix(".json")
        progress = read_platform_json(output.with_suffix(".progress.json"))
        if (
            not isinstance(progress, dict)
            or progress.get("status") != "COMPLETE"
            or progress.get("request_sha256") != plan["request_sha256"]
            or not output.is_file()
            or progress.get("output_sha256") != file_sha256(output)
        ):
            raise PlatformError("Alpha tag plan has no completed simulation evidence")
        rows = read_platform_json(output)
        if (
            not isinstance(rows, list)
            or sum(
                isinstance(row, dict)
                and row.get("alpha_id") == alpha_id
                and row.get("success") is True
                for row in rows
            )
            != 1
        ):
            raise PlatformError(
                "Alpha tag plan does not match the completed simulation"
            )
        endpoint = f"/alphas/{alpha_id}"
        details = self.transport.json(self.transport.request("GET", endpoint))
        if (
            not isinstance(details, dict)
            or details.get("id") != alpha_id
            or details.get("type") != plan.get("family")
        ):
            raise PlatformError(
                "Alpha tag plan readback does not match research evidence"
            )
        existing = details.get("tags", [])
        if not isinstance(existing, list) or any(
            not isinstance(tag, str) for tag in existing
        ):
            raise PlatformError("existing Alpha tags are unreadable")
        request = read_platform_json(request_path)
        desired = research_tags(request)
        if not request["label"].startswith("probe_") and any(
            isinstance(row, dict) and row.get("name") == "Power Pool Alpha"
            for row in (details.get("classifications") or [])
        ):
            desired.append("PowerPoolSelected")
        changes = {}
        merged = existing + [tag for tag in desired if tag not in existing]
        if merged != existing:
            changes["tags"] = merged
        if params.get("diagnostic") is True:
            if request["label"].startswith("probe_"):
                raise PlatformError("correlation tags apply only to production Alphas")
            if ra_correlation_check_state(details) != "pass":
                raise PlatformError(
                    "diagnostic tag requires current terminal RA evidence"
                )
            records = [
                row
                for row in ResearchRecordStore(self.state_root.parent).list("candidate")
                if row.get("alpha_id") == alpha_id
            ]
            diagnostic = diagnostic_properties(
                max(records, key=lambda row: row["updated_at"]) if records else None
            )
            if not diagnostic:
                raise PlatformError(
                    "diagnostic tag requires settled local or production correlation evidence"
                )
            current_name = details.get("name") or ""
            if current_name and not current_name.startswith(("pc_", "sc_")):
                diagnostic.pop("name", None)
            changes.update(
                {
                    key: value
                    for key, value in diagnostic.items()
                    if details.get(key) != value
                }
            )
        if params.get("apply") is not True:
            return {"alpha_id": alpha_id, "status": "preview", "changes": changes}
        if changes:
            self.transport.request("PATCH", endpoint, json=changes)
            latest = self.transport.json(self.transport.request("GET", endpoint))
            verified_tags = latest.get("tags") if isinstance(latest, dict) else None
            if (
                not isinstance(latest, dict)
                or latest.get("id") != alpha_id
                or any(
                    latest.get(key) != value
                    for key, value in changes.items()
                    if key != "tags"
                )
                or not isinstance(verified_tags, list)
                or any(not isinstance(tag, str) for tag in verified_tags)
                or not set(merged).issubset(verified_tags)
            ):
                raise PlatformError("Alpha tag write could not be verified by readback")
        result = {
            "alpha_id": alpha_id,
            "status": "applied" if changes else "already_applied",
            "changes": changes,
        }
        atomic_write_json(
            plan_path.with_suffix(".receipt.json"),
            {**result, "request_sha256": plan["request_sha256"]},
        )
        return result
