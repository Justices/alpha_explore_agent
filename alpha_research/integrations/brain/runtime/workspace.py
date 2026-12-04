"""Evidence paths bound to an immutable platform case."""

from alpha_research.state.filesystem import LocalFileSystem
from dataclasses import dataclass
from pathlib import Path
import re

from alpha_research.integrations.brain.common import PlatformError, _component
from alpha_research.simulation.ports import CaseBinding
from alpha_research.integrations.brain.runtime.evidence import read_platform_json


@dataclass(frozen=True)
class CaseWorkspace:
    state_root: Path
    snapshot_root: Path
    binding: CaseBinding | None

    def __post_init__(self):
        if self.binding is not None:
            _component(self.binding.case_key, "case key")
            _component(self.binding.run_id, "run ID")

    @property
    def root(self):
        return self.state_root / "platform"

    @property
    def case_key(self):
        if self.binding is None:
            raise PlatformError("operation requires an explicit research case")
        return self.binding.case_key

    @property
    def run_id(self):
        if self.binding is None:
            raise PlatformError("operation requires an explicit research case")
        return self.binding.run_id

    @property
    def case_root(self):
        return self.root / "cases" / self.case_key

    @property
    def run_root(self):
        return self.case_root / "sessions" / self.run_id

    def require_case(self):
        root = self.run_root
        LocalFileSystem.path(root).mkdir(parents=True, exist_ok=True)
        return root

    def batch_paths(self, batch_id, label, case_key=None, run_id=None):
        if (case_key is not None and case_key != self.case_key) or (
            run_id is not None and run_id != self.run_id
        ):
            raise PlatformError("request differs from its immutable case binding")
        root = self.require_case()
        if not isinstance(batch_id, str) or not re.fullmatch(
            r"\d{8}_\d{6}_[0-9a-f]{8}", batch_id
        ):
            raise PlatformError("invalid batch ID")
        if not isinstance(label, str) or not re.fullmatch(
            r"(?:production|super|probe_[1-9][0-9]*)", label
        ):
            raise PlatformError("invalid batch label")
        output = root / "batches" / f"{batch_id}_{label}.json"
        return {
            "request": output.with_suffix(".request.json"),
            "output": output,
            "receipt": output.with_suffix(".admission.json"),
            "progress": output.with_suffix(".progress.json"),
            "post_started": output.with_suffix(".post_started.json"),
        }

    def metadata(self, paths):
        progress = read_platform_json(paths["progress"])
        return {
            **self.binding.parameters,
            "field_cache_root": str(self.snapshot_root / "data_fields"),
            "output": str(paths["output"]),
            "progress": str(paths["progress"]),
            "resume_url": progress.get("resume_url"),
            "status": progress.get("status"),
        }
