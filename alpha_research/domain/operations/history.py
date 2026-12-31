"""Merge verified account history without changing any task, attempt or reservation."""

from alpha_research.simulation.platform_cache import platform_fingerprint, submission_key

from .common import Records, digest, encoded, require


def index_history(db: Records, origin, namespace, scan):
    require(db.exists("platform_account", source_type="LIVE", origin=origin, account_namespace=namespace), "42501")
    require(set(scan["scanned"]) == {"IS", "OS"} and scan["eligible"] == len(scan["entries"]))
    require(sum(scan["scanned"].values()) == scan["eligible"] + scan["skipped"] + scan["duplicate_across_stages"])
    entries = {}
    for entry in scan["entries"]:
        payload = entry["payload"]
        require(entry["stage"] in ("IS", "OS") and payload["type"] == "REGULAR")
        key = platform_fingerprint(payload)
        entries.setdefault(key, dict(entry, fingerprint=key, key_sha=submission_key(payload)))
    summary = {k: v for k, v in scan.items() if k != "entries"}
    scope = dict(domain_key="PLATFORM_REGULAR", contract="backtest_v2")
    indexed, keys = 0, sorted(entries)
    for start in range(0, len(keys), 1000):
        chunk = keys[start:start + 1000]
        known = {h["fingerprint"] for h in db.rows("backtest_fingerprint", **scope, fingerprint=chunk,
                                                   columns=("fingerprint",))}
        fresh = [key for key in chunk if key not in known]
        if not fresh:
            continue
        proof = db.proof("account", db.account_id, "history:" + digest(encoded(fresh)), "history_sync",
                         dict(origin=origin, account_namespace=namespace, cutoff=scan["cutoff"],
                              scanned=scan["scanned"], entries=[entries[key] for key in fresh]))
        observed = db.now()
        db.insert_many("backtest_fingerprint", [
            dict(scope, fingerprint=key, source_id=proof, observed_at=observed) for key in fresh
        ])
        indexed += len(fresh)
    return dict(summary, indexed=indexed, status="PARTIAL" if scan["unresolved"] else "complete")
