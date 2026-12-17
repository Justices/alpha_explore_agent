"""Shared verification of diagnostic probe Intent and receipt evidence."""

from alpha_research.state.store import read_json
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.workflows.regular.probe_groups import probe_groups
from alpha_research.state.trusted_evidence import read_trusted_json


def valid_probe_handle(path):
    """A dispatch acknowledgement is optional and never substitutes for a receipt."""
    if FS.path(path).is_symlink():
        return False
    if not FS.path(path).exists():
        return True
    handle = read_trusted_json(path, label="probe dispatch handle")
    return (isinstance(handle, dict) and handle.get("status") == "SUBMITTED"
            and isinstance(handle.get("job_id"), str) and bool(handle["job_id"]))


def has_only_completed_probes(batch_dir, intents, receipts, *, allow_results=False):
    """Verify that a batch contains only complete diagnostic probe readbacks."""
    names = {path.name for path in FS.iterdir(batch_dir)}
    if names.intersection({
        "simulation_intent.json", "simulation_raw.json",
        *(("results.json",) if not allow_results else ()),
        "gate.json", "void.json",
    }):
        return False
    plan = read_json(batch_dir / "probe_plan.json")
    probes = plan.get("probes") if isinstance(plan, dict) else None
    if not isinstance(probes, list) or not probes:
        return False
    groups = probe_groups(probes)
    expected_intents = {batch_dir / f"{group.name}_intent.json" for group in groups}
    if set(FS.rglob(batch_dir, "*_intent.json")) != expected_intents:
        return False
    evidence = {
        name for name in names
        if name.startswith("probe_") and name.endswith((
            "_intent.json", "_raw.json", "_response.json",
            "_readback.json", "_handle.json",
        ))
    }
    for group in groups:
        path = batch_dir / f"{group.name}_intent.json"
        expressions = group.expressions
        intent = intents.load(path).snapshot
        if (intent["status"] != "READ_BACK" or intent["workflow"] != "diagnostic"
                or [row["expression"] for row in intent["request"]["variants"]] != expressions):
            return False
        _, receipt = receipts.readback(path, expected_count=len(expressions))
        if any(row.get("success") is not True or row.get("expression") != expression
               for expression, row in zip(expressions, receipt.rows)):
            return False
        if not valid_probe_handle(batch_dir / f"{group.name}_handle.json"):
            return False
        evidence.difference_update(
            f"{group.name}_{suffix}.json"
            for suffix in ("intent", "raw", "response", "readback", "handle")
        )
    return not evidence
