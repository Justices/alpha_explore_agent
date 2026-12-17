"""Ordered diagnostic groups and their original, immutable runner identity."""

from dataclasses import dataclass, field

from alpha_research.simulation.intent import SimulationIntent
from alpha_research.simulation.receipts import SimulationReceiptStore
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.simulation.repository import IntentRepository
from alpha_research.workflows.regular.contracts import platform_settings, verified_runner
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.domain.simulation_limits import GROUP_SIZE


@dataclass(frozen=True)
class ProbeGroup:
    offset: int
    probes: tuple = field(compare=False)

    @property
    def name(self):
        return f"probe_{self.offset // GROUP_SIZE + 1}"

    def variants(self, dataset_id):
        return [
            {"name": f"probe_{self.offset + index}", "expression": probe["expression"],
             "dataset": dataset_id, "research": probe["research"]}
            for index, probe in enumerate(self.probes, start=1)
        ]

    @property
    def expressions(self):
        return [probe["expression"] for probe in self.probes]


def probe_groups(probes, *, start=0):
    return [ProbeGroup(offset, tuple(probes[offset:offset + GROUP_SIZE]))
            for offset in range(start, len(probes), GROUP_SIZE)]


def probe_intent_states(context, groups):
    """Read task progress from canonical intents, without replaying every receipt."""
    batch = context.batch_dir
    expected = [batch / f"{group.name}_intent.json" for group in groups]
    files = set(FS.rglob(batch, "*.json"))
    existing = {path for path in files if path.name.endswith("_intent.json")}
    if existing != set(expected[:len(existing)]):
        raise BatchRecoveryRequired("field prestudy requires the original diagnostic intent prefix")
    # In particular, a lost final intent is not proof that its group is new.
    labels = {group.name for group in groups[:len(existing)]}
    for ref in files:
        if ref.parent != batch or not ref.name.startswith("probe_"):
            continue
        prefix, suffix = ref.stem.rsplit("_", 1)
        if suffix in {"intent", "raw", "response", "readback", "handle"} and (
                prefix not in labels or ref.is_symlink()):
            raise BatchRecoveryRequired("orphaned diagnostic execution evidence")
    statuses = {}
    settings = platform_settings(context.scope, probe=True)
    for group, path in zip(groups, expected[:len(existing)]):
        record = read_trusted_json(path, label="diagnostic simulation intent")
        intent = SimulationIntent.from_record(record).snapshot
        verified_runner(intent, batch, context, group.name, group.variants(context.dataset_id), settings)
        status = intent["status"]
        if status in {"PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
            if any((batch / f"{group.name}_{suffix}.json").exists()
                   for suffix in ("handle", "response", "raw", "readback")):
                raise BatchRecoveryRequired("unsubmitted diagnostic has submission evidence")
        elif status not in {"POSTING", "OUTCOME_UNKNOWN", "READ_BACK", "RESPONSE_RECEIVED"}:
            raise BatchRecoveryRequired("unknown diagnostic intent status")
        statuses[group.name] = status
    return statuses


def validated_probe_prefix(context, groups):
    """Validate all saved receipts before starting any reader or requesting a slot."""
    statuses = probe_intent_states(context, groups)
    receipts = SimulationReceiptStore(IntentRepository(context.batch_dir))
    for group in groups[:len(statuses)]:
        status = statuses[group.name]
        path = context.batch_dir / f"{group.name}_intent.json"
        if status == "READ_BACK":
            _, receipt = receipts.readback(path, expected_count=len(group.probes))
            if [row.get("expression") for row in receipt.rows] != group.expressions:
                raise BatchRecoveryRequired("diagnostic receipt differs from frozen plan")
        elif status == "RESPONSE_RECEIVED":
            receipts.response(path)
    return statuses
