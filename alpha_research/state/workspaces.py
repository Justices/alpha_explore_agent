"""Fixed task workspace bindings, independent of research evidence location."""

from dataclasses import dataclass, replace
from contextlib import ExitStack
from pathlib import Path
from alpha_research.state.filesystem import LocalFileSystem
import re

from alpha_research.state.store import atomic_write_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.writer_lock import SingleWriterLock


def task_directory(root, task_id):
    if not isinstance(task_id, str) or re.fullmatch(r"[0-9a-f]{32}", task_id) is None:
        raise ValueError("invalid research task ID")
    root = LocalFileSystem.resolve(root)
    parts = [
        root / "state",
        root / "state" / "research_tasks",
        root / "state" / "research_tasks" / task_id,
    ]
    if any(LocalFileSystem.path(path).is_symlink() for path in parts):
        raise ValueError("research task directory symlink forbidden")
    return parts[-1]


@dataclass(frozen=True)
class WorkspaceBinding:
    shared_root: Path
    task_id: str
    layout: str = "isolated"
    research_id: str | None = None
    references: tuple[str, ...] = ()
    platform_sessions: tuple[tuple[str, str], ...] = ()
    read_references: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "shared_root", LocalFileSystem.resolve(self.shared_root))
        task_directory(self.shared_root, self.task_id)
        if self.layout not in {"isolated", "shared"}:
            raise ValueError("unsupported workspace layout")
        if self.layout == "isolated" and (
            self.research_id
            or self.references
            or self.platform_sessions
            or self.read_references
        ):
            raise ValueError("isolated workspace cannot claim shared evidence")
        if self.layout == "shared" and (
            not isinstance(self.research_id, str)
            or not self.research_id
            or not self.references
        ):
            raise ValueError("shared workspace requires exact research ownership")
        for ref in (*self.references, *self.read_references):
            path = Path(ref)
            if (
                not isinstance(ref, str)
                or path.is_absolute()
                or not path.parts
                or any(part in {".", ".."} for part in path.parts)
                or ref != path.as_posix()
            ):
                raise ValueError("invalid research workspace reference")
            current = self.shared_root
            for part in path.parts:
                current /= part
                if LocalFileSystem.path(current).is_symlink():
                    raise ValueError("research workspace reference is symlinked")
        for case, run in self.platform_sessions:
            if not all(
                isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value)
                for value in (case, run)
            ):
                raise ValueError("invalid platform session ownership")
        if LocalFileSystem.path(self.root).is_symlink() or LocalFileSystem.path(self.configuration).is_symlink():
            raise ValueError("research workspace symlink forbidden")

    @property
    def directory(self):
        return task_directory(self.shared_root, self.task_id)

    @property
    def retained_evidence(self):
        """A deleted task can still own outstanding platform receipts."""
        path = self.directory / "task.deleted.json"
        if not LocalFileSystem.path(path).exists():
            return False
        saved = read_strict_object(path, "deleted task identity")
        if saved.get("task_id") != self.task_id or saved.get("schema_version") != 1:
            raise ValueError("retained task identity differs from its workspace")
        return True

    @property
    def has_task_identity(self):
        return LocalFileSystem.path(self.directory / "task.json").is_file() or self.retained_evidence

    @property
    def root(self):
        return (
            self.shared_root
            if self.layout == "shared"
            else self.directory / "workspace"
        )

    @property
    def configuration(self):
        return (self.directory if self.layout == "shared" else self.root) / "config"

    @property
    def execution_lock(self):
        return (
            self.root
            / "state"
            / ("research-execution.lock" if self.layout == "shared" else "agent.lock")
        )

    def to_record(self):
        return {
            "schema_version": 1,
            "task_id": self.task_id,
            "layout": self.layout,
            "research_id": self.research_id,
            "references": list(self.references),
            "platform_sessions": [list(item) for item in self.platform_sessions],
            "read_references": list(self.read_references),
        }

    @classmethod
    def from_record(cls, root, record):
        if (
            not isinstance(record, dict)
            or set(record)
            != {
                "schema_version",
                "task_id",
                "layout",
                "research_id",
                "references",
                "platform_sessions",
                "read_references",
            }
            or record["schema_version"] != 1
        ):
            raise ValueError("invalid workspace binding schema")
        return cls(
            root,
            record["task_id"],
            record["layout"],
            record["research_id"],
            tuple(record["references"]),
            tuple(tuple(item) for item in record["platform_sessions"]),
            tuple(record["read_references"]),
        )

    def owns(self, target):
        candidate = LocalFileSystem.resolve(target)
        if self.layout == "isolated":
            return candidate.is_relative_to(self.root)
        if candidate.is_relative_to(self.shared_root / "runs"):
            for parent in (candidate, *candidate.parents):
                if not parent.is_relative_to(self.shared_root / "runs"):
                    break
                context = parent / "batch_context.json"
                if LocalFileSystem.path(context).is_file() and not LocalFileSystem.path(context).is_symlink():
                    row = read_strict_object(context, "batch context")
                    if row.get("research_id") == self.research_id:
                        return True
        return self._owns_campaign_optimization(candidate) or any(
            candidate == self.shared_root / ref
            or candidate.is_relative_to(self.shared_root / ref)
            for ref in self.references
        )

    def _owns_campaign_optimization(self, candidate):
        """Follow a newly persisted Dataset branch without widening shared ownership."""
        prefix = "regular:campaign:"
        if not self.research_id.startswith(prefix):
            return False
        campaign_id = self.research_id.removeprefix(prefix)
        directory = self.shared_root / "state/research_v1_1"
        match = re.fullmatch(r"([0-9a-f]{32})_simulation_intent\.json", candidate.name)
        if candidate.parent != directory / "optimization" or match is None:
            return False
        campaign = directory / "campaign_runs" / (campaign_id + ".json")
        if campaign.relative_to(self.shared_root).as_posix() not in self.references:
            return False
        if any(LocalFileSystem.path(p).is_symlink() for p in (candidate, *candidate.parents)):
            return False
        state = read_strict_object(campaign, "Campaign ownership")
        if state.get("campaign_id") != campaign_id or state.get("deleted_at"):
            return False
        run_id = match[1]
        for item in state.get("items", []):
            dataset_id = item.get("dataset_id")
            if not isinstance(dataset_id, str):
                continue
            review = (campaign.parent / "dataset_reviews" / campaign_id
                      / fingerprint_json({"dataset_id": dataset_id})[:32] / "review.json")
            if not LocalFileSystem.path(review).is_file() or any(LocalFileSystem.path(p).is_symlink() for p in (review, *review.parents)):
                continue
            row = read_strict_object(review, "Dataset branch ownership")
            if (row.get("schema_version") == 1 and row.get("dataset_id") == dataset_id
                    and row.get("optimization_run_id") == run_id
                    and row.get("optimization_intent_ref") == str(candidate)):
                intent = read_strict_object(candidate, "Dataset branch intent")
                return intent.get("workflow") == "optimization" and intent.get("run_id") == run_id
        return False

    def includes_record(self, row):
        if self.layout == "isolated":
            return True
        if row.get("research_id") == self.research_id:
            return True
        if (
            row.get("campaign_id")
            and self.research_id == "regular:campaign:" + row["campaign_id"]
        ):
            return True
        return any(
            isinstance(row.get(key), str)
            and Path(row[key]).is_absolute()
            and self.owns(row[key])
            for key in (
                "record_ref",
                "simulation_intent_ref",
                "candidate_ref",
                "branch_ref",
                "batch_dir",
                "source_ref",
                "path",
            )
        ) or any(
            isinstance(row.get(key), str)
            and Path(row[key]).is_absolute()
            and LocalFileSystem.resolve(row[key])
            in {self.shared_root / ref for ref in self.read_references}
            for key in ("path", "record_ref")
        )


class WorkspaceRegistry:
    def __init__(self, root):
        self.root = LocalFileSystem.resolve(root)

    def load(self, task_id):
        path = task_directory(self.root, task_id) / "workspace_binding.json"
        if LocalFileSystem.path(path).is_symlink():
            raise ValueError("workspace binding symlink forbidden")
        if not LocalFileSystem.path(path).exists():
            return WorkspaceBinding(self.root, task_id)
        record = read_strict_object(path, "workspace binding")
        if record.get("task_id") != task_id:
            raise ValueError("workspace binding identity differs from its path")
        return WorkspaceBinding.from_record(self.root, record)

    def list(self):
        directory = self.root / "state" / "research_tasks"
        if LocalFileSystem.path(directory).is_symlink():
            raise ValueError("task directory symlink forbidden")
        return (
            [
                self.load(path.name)
                for path in sorted(LocalFileSystem.iterdir(directory))
                if re.fullmatch(r"[0-9a-f]{32}", path.name)
            ]
            if LocalFileSystem.path(directory).exists()
            else []
        )

    def bind(self, binding):
        if binding.shared_root != self.root:
            raise ValueError("workspace binding belongs to another shared root")
        path = binding.directory / "workspace_binding.json"
        with SingleWriterLock(self.root / "state" / "workspace-bindings.lock"):
            if LocalFileSystem.path(path).exists():
                if self.load(binding.task_id) != binding:
                    raise ValueError("task workspace binding is immutable")
                return
            if self.overlapping_owners(binding):
                raise ValueError("research evidence already belongs to another task")
            atomic_write_json(path, binding.to_record())

    def overlapping_owners(self, binding):
        if binding.layout != "shared":
            return []
        return [
            other
            for other in self.list()
            if other.task_id != binding.task_id
            and other.layout == "shared"
            and (
                other.research_id == binding.research_id
                or set(other.platform_sessions) & set(binding.platform_sessions)
                or any(other.owns(self.root / ref) for ref in binding.references)
                or any(binding.owns(self.root / ref) for ref in other.references)
            )
        ]

    def migrate_research_binding(self, previous, replacement, *, evidence_ref):
        """Explicitly rebind verified research metadata, preserving admission evidence.

        Called under the supervisor and workspace execution leases. The saved
        before/after receipt makes interruption and operation retries auditable;
        no research receipt, policy, credential or operation request is rewritten.
        """
        if (
            previous.task_id != replacement.task_id
            or previous.shared_root != self.root
            or replacement.shared_root != self.root
            or previous.layout != "shared"
            or replacement.layout != "shared"
            or not set(previous.platform_sessions) <= set(replacement.platform_sessions)
        ):
            raise ValueError(
                "research binding migration changes its task or platform ownership"
            )
        if previous.research_id != replacement.research_id:
            match = re.fullmatch(
                r"(super|optimization):run:([0-9a-f]{32})", previous.research_id
            )
            if not match or not previous.platform_sessions:
                raise ValueError(
                    "only a verified native run binding can change research identity"
                )
        replacement = replace(
            replacement,
            references=tuple(
                sorted(set(previous.references) | set(replacement.references))
            ),
            read_references=tuple(
                sorted(set(previous.read_references) | set(replacement.read_references))
            ),
        )
        path = previous.directory / "workspace_binding.json"
        receipt = previous.directory / "workspace_binding_migration.json"
        with SingleWriterLock(self.root / "state" / "workspace-bindings.lock"):
            if self.load(previous.task_id) != previous:
                raise ValueError("workspace binding changed before migration")
            if self.overlapping_owners(replacement):
                raise ValueError(
                    "research has multiple task owners; ownership reconciliation is required"
                )
            before, after = previous.to_record(), replacement.to_record()
            if LocalFileSystem.path(receipt).exists():
                saved = read_strict_object(receipt, "workspace migration receipt")
                if (
                    saved.get("schema_version") != 1
                    or saved.get("task_id") != previous.task_id
                    or saved.get("before_sha256")
                    != fingerprint_json(saved.get("before"))
                    or saved.get("after_sha256") != fingerprint_json(saved.get("after"))
                ):
                    raise ValueError(
                        "workspace migration receipt identity or digest changed"
                    )
                if saved["after"] != before and saved["after"] != after:
                    raise ValueError(
                        "workspace migration receipt conflicts with current binding"
                    )
                original = saved["before"]
            else:
                original = before
            migration = {
                "schema_version": 1,
                "task_id": previous.task_id,
                "before": original,
                "after": after,
                "before_sha256": fingerprint_json(original),
                "after_sha256": fingerprint_json(after),
                "evidence_ref": str(evidence_ref),
            }
            atomic_write_json(receipt, migration)
            atomic_write_json(path, after)
        return replacement

    def verifies_admission_binding(self, binding, original):
        """Accept an original operation's binding only with its migration receipt."""
        path = binding.directory / "workspace_binding_migration.json"
        if not LocalFileSystem.path(path).exists():
            return False
        receipt = read_strict_object(path, "workspace migration receipt")
        return (
            receipt.get("schema_version") == 1
            and receipt.get("task_id") == binding.task_id
            and receipt.get("before") == original
            and receipt.get("after") == binding.to_record()
            and receipt.get("before_sha256") == fingerprint_json(original)
            and receipt.get("after_sha256") == fingerprint_json(binding.to_record())
        )

    def owner(self, target):
        matches = [
            binding
            for binding in self.list()
            if binding.owns(target) and binding.has_task_identity
        ]
        if len(matches) > 1:
            raise ValueError("research evidence has multiple task owners")
        return matches[0] if matches else None

    def platform_owner(self, marker, saved):
        candidate = LocalFileSystem.resolve(marker)
        matches = []
        for binding in self.list():
            if not binding.has_task_identity:
                continue
            if binding.layout == "isolated" and candidate.is_relative_to(binding.root):
                matches.append(binding.task_id)
            elif binding.layout == "shared" and any(
                candidate.is_relative_to(
                    self.root / "state" / "platform" / "cases" / case / "sessions" / run
                )
                for case, run in binding.platform_sessions
            ):
                matches.append(binding.task_id)
        explicit = saved.get("task_id")
        if explicit is not None:
            binding = self.load(explicit)
            if not binding.has_task_identity or not candidate.is_relative_to(
                binding.root / "state" / "platform"
            ):
                raise ValueError(
                    "platform marker task identity conflicts with workspace"
                )
            matches.append(explicit)
        owners = set(matches)
        if len(owners) > 1:
            raise ValueError("platform submission has conflicting task owners")
        return next(iter(owners)) if owners else None


def admitted_identity(workspace, environment):
    task_id = environment.get("ALPHA_RESEARCH_TASK_ID")
    shared = environment.get("ALPHA_BRAIN_SHARED_ROOT")
    if not task_id and not shared:
        return None
    if not task_id or not shared:
        raise ValueError("incomplete admitted workspace identity")
    root = LocalFileSystem.resolve(shared)
    if WorkspaceRegistry(root).load(task_id).root != LocalFileSystem.resolve(workspace):
        raise ValueError("admitted workspace does not match its fixed binding")
    return root, task_id


class SharedWorkspaceLease:
    """Exclude original child processes while changing shared evidence ownership."""

    def __init__(self, root):
        self.root = LocalFileSystem.resolve(root)
        self.stack = None

    def __enter__(self):
        stack = ExitStack()
        try:
            stack.enter_context(
                SingleWriterLock(self.root / "state/research-execution.lock")
            )
            for path in sorted(
                LocalFileSystem.glob(self.root / "state/logs/workbench", "*.launch.json")
            ):
                read_strict_object(path, "original launch manifest")
                lease = path.with_name(
                    path.name.removesuffix(".launch.json") + ".child.lock"
                )
                if LocalFileSystem.path(lease).is_symlink():
                    raise ValueError("original process lease is symlinked")
                stack.enter_context(SingleWriterLock(lease))
        except BaseException:
            stack.close()
            raise
        self.stack = stack
        return self

    def __exit__(self, *exc):
        return self.stack.__exit__(*exc)
