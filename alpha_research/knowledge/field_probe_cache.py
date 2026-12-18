"""Verified diagnostic records and durable single-flight ownership."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import math
import re

from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.knowledge.field_profiles import _component

PROBE_CONTRACT = "field_probe_v1"
_DYNAMIC = {"coverage", "dateCoverage", "zeroFraction", "alphaCount", "userCount", "valueScore"}


def probe_cache_scope(context):
    scope = context.scope
    if getattr(context, "field_diagnostics_contract", None) == "field_diagnostics_v3":
        return {key: scope[key] for key in ("region", "delay", "universe")}
    return scope


def probe_field_definition(field):
    """Exactly the source definition already bound by probe identities."""
    return {key: value for key, value in field.items() if key not in _DYNAMIC}


def probe_identity(*, account, dataset, scope, field, probe, settings, operator_catalog,
                   operator_definitions_sha256=None, shared_scope=False):
    definition = probe_field_definition(field)
    if shared_scope:
        scope = {key: scope[key] for key in ("region", "delay", "universe")}
    return {"contract": "field_probe_v2" if shared_scope else PROBE_CONTRACT, "account_namespace": account,
            "platform_origin": "https://api.worldquantbrain.com",
            "dataset_id": dataset, "scope": scope, "field_id": field["id"],
            "field_definition_sha256": fingerprint_json(definition),
            "dimension": probe["dimension"], "parameter": probe["parameter"],
            "adapter": probe["adapter"], "expression": probe["expression"],
            "settings": settings,
            "operator_definitions_sha256": (operator_definitions_sha256
                if operator_definitions_sha256 is not None else fingerprint_json(operator_catalog))}


def _safe(path):
    if any(FS.path(p).is_symlink() for p in (path, *path.parents)):
        raise ValueError("untrusted diagnostic knowledge path")
    return path


def _stamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _counts(row):
    detail = row.get("details")
    data = detail.get("is") if isinstance(detail, dict) else None
    if not isinstance(data, dict):
        return None
    values = [data.get("longCount"), data.get("shortCount")]
    if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values):
        return None
    return {"long_count": values[0], "short_count": values[1]}


def valid_observation(record, identity):
    if not isinstance(record, dict) or record.get("identity") != identity:
        return False
    row, source = record.get("readback"), record.get("source")
    return (isinstance(row, dict) and row.get("expression") == identity["expression"]
            and row.get("success") is True and isinstance(row.get("alpha_id"), str)
            and bool(row["alpha_id"]) and isinstance(row.get("details"), dict)
            and row["details"].get("id", row["alpha_id"]) == row["alpha_id"]
            and isinstance(source, dict) and source.get("account_namespace") == identity["account_namespace"]
            and all(isinstance(source.get(k), str) and re.fullmatch(r"[0-9a-f]{64}", source[k])
                    for k in ("response_sha256", "receipt_sha256", "intent_sha256"))
            and _stamp(record.get("observed_at")) is not None
            and record.get("counts") == _counts(row)
            and record.get("status") == ("PARTIAL" if _counts(row) is not None else "UNKNOWN"))


def make_observation(identity, row, source, observed_at):
    record = {"identity": identity, "readback": row, "source": source,
              "observed_at": observed_at, "counts": _counts(row),
              "status": "PARTIAL" if _counts(row) is not None else "UNKNOWN"}
    if not valid_observation(record, identity):
        raise ValueError("diagnostic readback is not bound to its exact probe")
    return record


class FieldProbeRepository:
    def __init__(self, root, account, dataset, scope):
        if not isinstance(account, str) or not re.fullmatch(r"[0-9a-f]{64}", account):
            raise ValueError("verified diagnostic account required")
        self.root = (Path(root) / "data_fields" / _component(scope["region"])
                     / _component(str(scope["delay"])) / _component(scope["universe"])
                     / _component(dataset) / "diagnostics"
                     / fingerprint_json({"account": account, "scope": scope}))
        self.account, self.dataset, self.scope = account, dataset, scope

    def _directory(self, identity):
        if (identity["account_namespace"] != self.account or identity["dataset_id"] != self.dataset
                or identity["scope"] != self.scope):
            raise ValueError("diagnostic cache identity mismatch")
        return _safe(self.root / fingerprint_json(identity["field_id"]) / fingerprint_json(identity))

    def previous_conditions(self, field, *, owner=None):
        """Exclusion only. History never authorizes reusing stale counts as fresh evidence."""
        folder = _safe(self.root / fingerprint_json(field["id"]))
        if not FS.path(folder).exists():
            return set()
        definition = fingerprint_json(probe_field_definition(field))
        seen = set()
        for item in FS.path(folder).iterdir():
            if not re.fullmatch(r"[0-9a-f]{64}", item.name):
                continue
            directory = _safe(folder / item.name)
            claim = _safe(directory / "pending.json")
            if FS.path(claim).exists() and (owner is None or read_json(claim) != owner):
                # A pending owner does not identify the parameter. Never assume it is free.
                raise ValueError("该字段有待核对的诊断提交，请先查看原任务")
            latest = _safe(directory / "latest.json")
            if not FS.path(latest).exists():
                if FS.path(directory / "versions").exists():
                    raise ValueError("已有诊断版本无法核验，已停止补测")
                continue
            index = read_json(latest)
            digest = index.get("sha256") if isinstance(index, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("已有诊断索引无法核验，已停止补测")
            record = read_json(_safe(directory / "versions" / (digest + ".json")))
            identity = record.get("identity") if isinstance(record, dict) else None
            if (not isinstance(identity, dict) or fingerprint_json(record) != digest
                    or identity.get("field_id") != field["id"] or self._directory(identity) != directory
                    or not valid_observation(record, identity)):
                raise ValueError("已有诊断记录无法核验，已停止补测")
            if identity["field_definition_sha256"] == definition:
                seen.add((identity["dimension"], identity["parameter"]))
        return seen

    def lookup(self, identity, *, ttl_days=7, now=None):
        return self._lookup_directory(self._directory(identity), identity, ttl_days=ttl_days, now=now)

    def _lookup_directory(self, directory, identity, *, ttl_days, now=None):
        latest = read_json(_safe(directory / "latest.json"))
        if not isinstance(latest, dict):
            return None
        digest = latest.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
        record = read_json(_safe(directory / "versions" / (digest + ".json")))
        if not valid_observation(record, identity) or fingerprint_json(record) != digest:
            return None
        now = now or datetime.now(timezone.utc)
        if not timedelta(0) <= now - _stamp(record["observed_at"]) <= timedelta(days=ttl_days):
            return None
        return record

    def claim_or_lookup(self, identity, owner, *, ttl_days):
        directory = self._directory(identity)
        claim = _safe(directory / "pending.json")
        try:
            with SingleWriterLock(directory / ".publish.lock"):
                # Recheck under the lock without recomputing the identity path.
                cached = self._lookup_directory(directory, identity, ttl_days=ttl_days)
                if cached is not None:
                    return "cached", cached
                if FS.path(claim).exists():
                    return ("claimed", None) if read_json(claim) == owner else ("pending", None)
                atomic_write_json(claim, owner)
                return "claimed", None
        except WriterLockError:
            return "pending", None

    def publish(self, identity, record, owner):
        if not valid_observation(record, identity):
            raise ValueError("unverified diagnostic observation")
        directory = self._directory(identity)
        digest = fingerprint_json(record)
        path = _safe(directory / "versions" / (digest + ".json"))
        claim = _safe(directory / "pending.json")
        with SingleWriterLock(directory / ".publish.lock"):
            if read_json(claim) != owner:
                if not FS.path(claim).exists() and read_json(path) == record:
                    return digest
                raise ValueError("diagnostic claim belongs to another execution")
            if FS.path(path).exists() and read_json(path) != record:
                raise ValueError("immutable diagnostic evidence changed")
            if not FS.path(path).exists():
                atomic_write_json(path, record)
            atomic_write_json(_safe(directory / "latest.json"), {"sha256": digest})
            FS.path(claim).unlink()
            return digest
