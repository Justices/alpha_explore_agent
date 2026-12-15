"""Shared verification of diagnostic probe Intent and receipt evidence."""

from alpha_research.state.store import read_json


def has_only_completed_probes(batch_dir, intents, receipts, *, allow_results=False):
    """Verify that a batch contains only complete diagnostic probe readbacks."""
    names = {path.name for path in batch_dir.iterdir()}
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
    expected_intents = {
        batch_dir / f"probe_{number}_intent.json"
        for number in range(1, (len(probes) + 7) // 8 + 1)
    }
    if set(batch_dir.rglob("*_intent.json")) != expected_intents:
        return False
    evidence = {
        name for name in names
        if name.startswith("probe_") and name.endswith((
            "_intent.json", "_raw.json", "_response.json",
            "_readback.json", "_handle.json",
        ))
    }
    for number, offset in enumerate(range(0, len(probes), 8), start=1):
        path = batch_dir / f"probe_{number}_intent.json"
        expressions = [probe["expression"] for probe in probes[offset:offset + 8]]
        intent = intents.load(path).snapshot
        if (intent["workflow"] != "diagnostic"
                or [row["expression"] for row in intent["request"]["variants"]] != expressions):
            return False
        _, receipt = receipts.readback(path, expected_count=len(expressions))
        if any(row.get("success") is not True or row.get("expression") != expression
               for expression, row in zip(expressions, receipt.rows)):
            return False
        evidence.difference_update(
            f"probe_{number}_{suffix}.json"
            for suffix in ("intent", "raw", "response", "readback")
        )
    return not evidence
