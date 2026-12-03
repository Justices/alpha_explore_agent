"""Durable group identities and validation against the parent research scope."""
import hashlib
from copy import deepcopy
from pathlib import Path
from alpha_research.state.store import read_json
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import _sha, GROUP_SIZE


class ExpressionGroupRepository:
    def __init__(self, batch_dir, context):
        self.batch = Path(batch_dir)
        self.context = deepcopy(context)
        self.plan_path = self.batch / "field_research_plan.json"

    def child(self, index):
        suffix = hashlib.sha256(f"{self.batch.name}:{index}".encode()).hexdigest()[:8]
        return self.batch / "execution" / f"{self.batch.name[:-8]}{suffix}"


    def load_group(self, entry):
        index = entry.get("group")
        if type(index) is not int or index < 1:
            raise BatchRecoveryRequired("invalid field group index")
        expected = self.batch / "execution_plans" / f"{index:04d}.json"
        if (entry.get("ref") != str(expected.relative_to(self.batch))
                or expected.is_symlink() or not expected.is_file()
                or _sha(expected) != entry.get("sha256")):
            raise BatchRecoveryRequired("field group fingerprint changed")
        group = read_json(expected)
        if (not isinstance(group, dict) or group.get("group") != index
                or group.get("dataset_id") != self.context["dataset_id"]
                or group.get("simulation_settings") != platform_settings(self.context["scope"])
                or not isinstance(group.get("variants"), list)
                or not 1 <= len(group["variants"]) <= GROUP_SIZE
                or len(group["variants"]) != entry.get("size")):
            raise BatchRecoveryRequired("field group settings or variants changed")
        return expected, group


