"""Review history and current eligibility are independent Workbench projections."""

from operator import itemgetter

from alpha_research.domain.pagination import page_rows

from .common import Facts, digest, encoded
from .reviews import effective_assessments, review_policy, saved_review_checks

_METRICS = ("sharpe", "fitness", "turnover", "weight", "drawdown", "coverage")
_CURRENT = ("review_id", "candidate_status", "preferred_status")
_VERSION = ("alpha_id", "review_id", "effective", "preferred", *("current_" + k for k in _CURRENT))


def _pool(db, policy):
    return {c["alpha_id"]: c for c in effective_assessments(db, policy, saved_review_checks(db))}


def _metrics(row):
    return dict(**{k: row[k] for k in _METRICS}, prod=row["prod_corr"], self=row["self_corr"],
                pairwise=row["pairwise_max_abs"])


def _current(row):
    return {"current_" + k: row.get(k) for k in _CURRENT}


def evaluation_rows(db: Facts, runs, opts):
    policy = opts.get("policy")
    pool = _pool(db, policy)
    history = db.rows("assessment_history", project_id=db.project_id, research_id=list(runs))
    db.prefetch(h["audit_id"] for h in history)
    for row in history:
        current = pool.get(row["alpha_id"], {})
        preferred = opts.get("kind") == "preferred"
        qualified = None
        if current:
            qualified = (current["review_id"] == row["review_id"] and current["candidate_status"] == "CANDIDATE"
                         and (not preferred or current["preferred_status"] == "PREFERRED"))
        metrics = _metrics(row)
        doc = db.doc(row["audit_id"])["request"]
        gate = doc.get("assessment", {}).get("audit", {}).get("gate", {})
        evidence = doc.get("evidence", {})
        policy_sha = review_policy(policy, row["workflow"])
        yield row["review_id"], dict(
            id=row["review_id"], alpha_id=row["alpha_id"], task_id=runs[row["research_id"]]["task_id"],
            updated_at=row["reviewed_at"], policy_sha256=row["policy_sha"], evidence_sha256=row["evidence_sha"],
            source_ref=row["source_ref"], candidate_ref=row["candidate_ref"],
            recorded_candidate=row["candidate_status"], recorded_preferred=row["preferred_status"],
            **_current(current), current_reviewed_at=current.get("reviewed_at"), qualified=qualified,
            candidate_id=row["candidate_id"], candidate_status=row["candidate_status"], preferred_status=row["preferred_status"],
            status=row["preferred_status"] if preferred else row["candidate_status"], workflow=row["workflow"],
            region=row["region"], policy_current=row["policy_sha"] == policy_sha if policy_sha is not None else None,
            evidence_id=row["audit_id"], evidence_origin="PLATFORM_READBACK", ra_fail_count=row["ra_fail_count"],
            **metrics, correlations={"prod": metrics["prod"], "self": metrics["self"], "pairwise": evidence.get("pairwise")},
            failures=gate.get("failures"), pending=gate.get("pending"),
            evidence_refs={"local_self_correlation": (evidence.get("evidence_refs") or {}).get("local_self_correlation")})


def _entries(db, policy, tid):
    pool = _pool(db, policy)
    runs = db.rows("visible_run", project_id=db.project_id, columns=("task_id", "research_id"),
                   **({"task_id": tid} if tid else {}))
    tasks = {r["research_id"]: r["task_id"] for r in runs}
    history = db.rows("assessment_history", project_id=db.project_id, research_id=list(tasks))
    # Ties on time, candidate and revision use the lexicographically first review identifier.
    ranked = sorted(history, key=itemgetter("review_id"), reverse=True)
    ranked.sort(key=itemgetter("reviewed_at", "candidate_id", "review_no"))
    latest = {r["alpha_id"]: r for r in ranked}
    entries = []
    for alpha in sorted(latest):
        row = latest[alpha]
        current = pool.get(alpha, {})
        if tid is None and not current:
            continue
        applies = current.get("review_id") == row["review_id"]
        status = current["candidate_status"] if applies else "SUPERSEDED"
        preferred = current["preferred_status"] if applies else "NOT_CANDIDATE"
        record = {k: v for k, v in row.items() if k not in ("account_id", "project_id")}
        record.update(task_id=tasks[row["research_id"]], effective=status, preferred=preferred, **_current(current),
                      metrics=_metrics(row), recorded_candidate=row["candidate_status"], recorded_preferred=row["preferred_status"],
                      candidate_status=status, preferred_status=preferred, latest_updated_at=row["reviewed_at"],
                      latest_policy_sha256=row["policy_sha"], latest_evidence_sha256=row["evidence_sha"])
        entries.append(record)
    return entries


def _matches(row, opts):
    if opts.get("ids") is not None and row["alpha_id"] not in opts["ids"]:
        return False
    if opts.get("q") and opts["q"].casefold() not in (row["alpha_id"] + " " + row["candidate_id"]).casefold():
        return False
    if any(opts.get(k) and row[k] != opts[k] for k in ("region", "workflow")):
        return False
    if opts.get("status") and row["effective"] != opts["status"]:
        return False
    if opts.get("qualification") and (row["effective"] != "CANDIDATE"
            or opts["qualification"] == "preferred" and row["preferred"] != "PREFERRED"):
        return False
    for key, minimum, limit in opts.get("bounds", []):
        value = row["metrics"].get(key)
        if value is None or (value < limit if minimum else value > limit):
            return False
    return True


def alpha_browser(db: Facts, policy, tid, opts):
    entries = _entries(db, policy, tid)
    matches = [row for row in entries if _matches(row, opts)]
    if opts["direction"] == "desc":
        matches.reverse()
    page = page_rows(matches, page=opts["page"], page_size=opts["page_size"])
    filters = {k: v for k, v in opts.items() if k not in ("page", "page_version")}
    revision = [[e[k] for k in _VERSION] for e in entries]
    page["page_version"] = digest(encoded([db.account_id, db.project_id, policy, tid, filters, revision]))
    page["options"] = dict(regions=sorted({e["region"] for e in entries}),
                           workflows=sorted({e["workflow"] for e in entries}),
                           statuses=sorted({e["effective"] for e in entries}),
                           metrics=sorted({k for e in entries for k, v in e["metrics"].items() if v is not None}))
    candidates = [e for e in entries if e["effective"] == "CANDIDATE"]
    page["pool"] = dict(status="available", alpha_count=len(entries), candidate_count=len(candidates),
                        preferred_count=sum(e["preferred"] == "PREFERRED" for e in candidates))
    return page
