"""BRAIN-native Super scope, schema and submitted-pool preflight."""
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.state.store import atomic_write_json
from alpha_research.expressions.super_alpha import SuperScopeError


class SuperScopeResolver:
    def __init__(self, *, gateway, state_root, records):
        self.gateway = gateway
        self.state_root = Path(state_root).resolve()
        self.records = records

    def prepare(self, *, region: str, objective: str, delay: int | None=None, run_id: str | None=None):
        if not isinstance(region, str) or not region:
            raise SuperScopeError("Region is required")
        if not isinstance(objective, str) or not objective.strip():
            raise SuperScopeError("objective is required")
        run_id = run_id or uuid4().hex
        gateway = PlatformCasePort(self.gateway, CaseBinding(run_id, run_id))
        options = gateway.call("get_platform_setting_options")
        rows = options.get("instrument_options") if isinstance(options, dict) else None
        if not isinstance(rows, list):
            raise SuperScopeError("platform settings are unreadable")
        allowed_delays = sorted({row["Delay"] for row in rows if isinstance(row, dict)
                                 and row.get("InstrumentType") == "EQUITY"
                                 and row.get("Region") == region
                                 and isinstance(row.get("Delay"), int)})
        if not allowed_delays or delay is not None and delay not in allowed_delays:
            raise SuperScopeError("Region/Delay is not supported by platform settings")
        schema = gateway.call("get_simulation_settings_schema")
        if not isinstance(schema, dict):
            raise SuperScopeError("Super settings schema is unavailable")
        super_keys = ("selectionHandling", "selectionLimit", "componentActivation")
        super_schema = {key: schema[key] for key in super_keys if key in schema}
        if not super_schema:
            raise SuperScopeError("dedicated Super settings are absent from platform schema")
        alphas = []
        offset = 0
        page_size = 100
        while True:
            page = gateway.call("get_user_alphas", stage="OS",
                                limit=page_size, offset=offset)
            if not isinstance(page, dict) or not isinstance(page.get("results"), list):
                raise SuperScopeError("submitted Alpha catalog is unreadable")
            batch = page["results"]
            alphas.extend(batch)
            offset += len(batch)
            count = page.get("count")
            if isinstance(count, int) and offset >= count:
                break
            if not batch:
                if count is not None and offset < count:
                    raise SuperScopeError("submitted Alpha catalog is incomplete")
                break
            if len(batch) < page_size and count is None:
                break
            if offset >= 100000:
                raise SuperScopeError("submitted Alpha catalog exceeds safety limit")
        eligible = []
        unresolved = []
        for row in alphas:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                unresolved.append({"reason": "unreadable_alpha_row"})
                continue
            if str(row.get("status") or "").upper() != "ACTIVE":
                continue
            settings = row.get("settings")
            if not isinstance(settings, dict) or not settings.get("region"):
                unresolved.append({"alpha_id": row["id"],
                                   "reason": "active_alpha_settings_unreadable"})
                continue
            if settings["region"] != region:
                continue
            if delay is not None and settings.get("delay") != delay:
                continue
            eligible.append({"alpha_id": row["id"], "type": row.get("type"),
                             "region": settings["region"], "delay": settings.get("delay")})
        record = {"schema_version": 1, "run_id": run_id,
                  "workflow": "super", "region": region, "objective": objective,
                  "requested_delay": delay, "allowed_delays": allowed_delays,
                  "platform_super_schema": super_schema,
                  "active_submitted_pool": eligible, "unresolved": unresolved,
                  "simulation_invoked": False, "alpha_submission_invoked": False,
                  "observed_at": datetime.now(timezone.utc).isoformat(),
                  "status": "prepared" if eligible and not unresolved else "unresolved"}
        path = (self.state_root / "state" / "research_v1_1" /
                "super_runs" / f"{run_id}.json")
        atomic_write_json(path, record)
        now = record["observed_at"]
        self.records.put("super_run", {
            "schema_version": 1, "run_id": run_id, "workflow": "super",
            "region": region, "objective": objective,
            "budget": {"limits": {"experiments": 1},
                       "reserved": {"experiments": 0},
                       "used": {"experiments": 0}},
            "platform_record_ref": str(path),
            "platform_super_schema": super_schema,
            "active_submitted_pool_ref": str(path),
            "simulation_intent_ref": None, "readback_ref": None,
            "audit_ref": None, "unresolved": unresolved,
            "simulation_invoked": False, "alpha_submission_invoked": False,
            "status": record["status"], "created_at": now, "updated_at": now})
        return {"run_id": run_id, "status": record["status"],
                "eligible_alpha_count": len(eligible),
                "unresolved_count": len(unresolved), "simulation_invoked": False,
                "alpha_submission_invoked": False, "record_ref": str(path)}
