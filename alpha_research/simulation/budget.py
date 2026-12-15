"""Durable task-wide expression allowance, charged before a possible POST."""
from alpha_research.state.filesystem import LocalFileSystem
import json
import hashlib
from pathlib import Path
from threading import RLock

from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock


class SimulationBudgetExceeded(RuntimeError):
    """The next complete expression group would exceed the user's allowance."""


class SimulationBudget:
    """Share one allowance across probes, production and optimization branches.

    Reservations are conservative attempt charges: a lost response, crash or
    rejected request never silently refunds permission for another expression.
    Recovery of the same intent does not create another charge or POST.
    """

    def __init__(self, root, *, owner, limit=None, owns=None):
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("simulation limit must be a positive integer")
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("simulation budget requires an owner")
        self.root = LocalFileSystem.resolve(root)
        self.owner = owner
        self.owns = owns or (lambda path: LocalFileSystem.resolve(path).is_relative_to(self.root))
        self.path = self.root / "state" / "simulation_budgets" / (hashlib.sha256(owner.encode()).hexdigest() + ".json")
        self._lock = RLock()
        with self._lock, self._lease():
            if LocalFileSystem.path(self.path).exists():
                record = self._read()
                if limit is not None and record["limit"] != limit:
                    raise ValueError("saved simulation limit cannot be changed")
            else:
                # Missing accounting is not a fresh authorization when this
                # owner already has possibly submitted operations.
                if limit is not None:
                    from alpha_research.simulation.intent import SimulationIntent
                    for path in LocalFileSystem.rglob(self.root, "*intent.json"):
                        if not self.owns(path):
                            continue
                        raw = json.loads(LocalFileSystem.path(path).read_text(encoding="utf-8"))
                        if isinstance(raw, dict) and raw.get("workflow") in {
                            "regular", "diagnostic", "optimization", "super"
                        } and SimulationIntent.from_record(raw).status not in {
                            "PREPARED", "STOPPED_BEFORE_SUBMISSION"
                        }:
                            raise ValueError("simulation budget missing for existing submission evidence")
                atomic_write_json(self.path, {
                    "schema_version": 1, "owner": owner, "limit": limit, "reservations": {},
                })

    def _lease(self):
        if any(LocalFileSystem.path(p).is_symlink() for p in (self.path, *self.path.parents)):
            raise ValueError("simulation budget cannot traverse a symlink")
        return SingleWriterLock(self.path.with_suffix(".lock"))

    def _read(self):
        try:
            record = json.loads(LocalFileSystem.path(self.path).read_text(encoding="utf-8"))
            limit = record["limit"]
            reservations = record["reservations"]
            if (record["schema_version"] != 1 or record.get("owner") != self.owner
                    or limit is not None and (type(limit) is not int or limit < 1)
                    or not isinstance(reservations, dict)):
                raise ValueError
            for key, item in reservations.items():
                if (not isinstance(key, str) or not key
                        or not isinstance(item, dict)
                        or type(item.get("count")) is not int or item["count"] < 1
                        or not isinstance(item.get("request_sha256"), str)
                        or len(item["request_sha256"]) != 64):
                    raise ValueError
            if limit is not None and sum(r["count"] for r in reservations.values()) > limit:
                raise ValueError
            return record
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError("simulation budget is missing or invalid") from exc

    @staticmethod
    def _count(request):
        if "selection" in request and "combo" in request:
            return 1
        variants = request.get("variants")
        if (not isinstance(variants, list) or not variants
                or any(not isinstance(row, dict)
                       or not isinstance(row.get("expression"), str)
                       or not row["expression"].strip() for row in variants)):
            raise ValueError("simulation budget requires explicit expressions")
        return len(variants)

    def reserve(self, path, intent):
        original = Path(path).absolute()
        if (any(LocalFileSystem.path(p).is_symlink() for p in (original, *original.parents))
                or not LocalFileSystem.resolve(original).is_relative_to(self.root)):
            raise ValueError("simulation budget intent is outside its workspace")
        if not self.owns(original):
            raise ValueError("simulation budget intent belongs to another owner")
        key = LocalFileSystem.resolve(original).relative_to(self.root).as_posix()
        evidence = intent.snapshot
        charge = {"count": self._count(evidence["request"]),
                  "request_sha256": evidence["request_sha256"]}
        with self._lock, self._lease():
            record = self._read()
            existing = record["reservations"].get(key)
            if existing is not None:
                if existing != charge:
                    raise ValueError("reserved simulation request changed")
                return
            used = sum(item["count"] for item in record["reservations"].values())
            if record["limit"] is not None and used + charge["count"] > record["limit"]:
                raise SimulationBudgetExceeded(
                    f"simulation expression limit reached: {used}/{record['limit']}; "
                    f"next group requires {charge['count']}")
            record["reservations"][key] = charge
            atomic_write_json(self.path, record)

    def ensure_available(self, count=1):
        snapshot = self.snapshot()
        if snapshot["remaining"] is not None and count > snapshot["remaining"]:
            raise SimulationBudgetExceeded(
                f"simulation expression limit reached: {snapshot['used']}/{snapshot['limit']}; next group requires {count}")

    def snapshot(self):
        with self._lock, self._lease():
            record = self._read()
        used = sum(item["count"] for item in record["reservations"].values())
        return {"owner": self.owner, "limit": record["limit"], "used": used,
                "remaining": None if record["limit"] is None else record["limit"] - used,
                "intent_count": len(record["reservations"]), "ledger_ref": str(self.path)}
