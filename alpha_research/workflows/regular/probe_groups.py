from dataclasses import dataclass, field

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
