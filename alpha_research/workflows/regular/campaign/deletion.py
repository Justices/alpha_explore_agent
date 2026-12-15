"""Build a deletion plan from originating identities, never arbitrary references."""

import hashlib
import json
from pathlib import Path
import re

from alpha_research.state.deletion import LocalDeletionTransaction
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.store import read_json
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.campaign.contracts import _key


class CampaignDeletionPlan:
    def __init__(self, root, records, path, state):
        self.root, self.records, self.path = FS.resolve(root), records, path
        self.campaign_id = state["campaign_id"]
        self.research_ids = {"regular:campaign:" + self.campaign_id}
        self.paths, self.replacements, self.batches, self.sessions = set(), {}, set(), set()
        self.branch_ids, self.run_ids, self.candidate_ids = set(), set(), set()
        self._campaign(state)
        self._optimization()
        self._evaluations()
        self._models()
        self._local_projections()

    def _rows(self, folder, pattern="*.json"):
        for path in FS.glob(folder, pattern):
            row = read_json(path)
            if isinstance(row, dict):
                yield path, row

    def _family(self, path):
        self.paths.add(path)
        self.paths.update(FS.glob(path.parent, path.stem + ".*"))

    def _under(self, value, parents):
        if not isinstance(value, str) or not value:
            return False
        path = Path(value)
        if not path.is_absolute():
            return False
        path = FS.resolve(path)
        return any(path.is_relative_to(parent) for parent in parents)

    def _session(self, case, run):
        if all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]+", x) for x in (case, run)):
            path = self.root / "state/platform/cases" / case / "sessions" / run
            self.sessions.add(path)
            self.paths.add(path)

    def _campaign(self, state):
        campaign = self.campaign_id
        self.paths.update({self.path, self.path.with_name(campaign + "_scope_plan.json"),
                           self.path.with_name(campaign + "_summary.json"),
                           self.path.parent / "field_pools" / campaign,
                           self.path.parent / "dataset_reviews" / campaign})
        self._family(self.records.path_for("campaign", campaign))
        for item in state.get("items", []):
            subtask = _key({"campaign_id": campaign, "dataset_id": item["dataset_id"]})
            combination = _key({"subtask_id": subtask,
                                **{k: item[k] for k in ("region", "delay", "universe")}})
            self._family(self.records.path_for("dataset_subtask", subtask))
            self._family(self.records.path_for("combination", combination))
        for path, row in self._rows(self.root / "runs", "*/*/*/*/*/batch_context.json"):
            if row.get("research_id") in self.research_ids:
                self.batches.add(path.parent)
                self.paths.add(path.parent)
                self._session(row.get("platform_case_key"), row.get("platform_run_id"))
        # Campaign field discovery has its own platform session.
        self._session(campaign, campaign)
        for path in FS.rglob(self.path.parent / "dataset_reviews" / campaign, "review.json"):
            run_id = (read_json(path) or {}).get("optimization_run_id")
            if isinstance(run_id, str) and re.fullmatch(r"[0-9a-f]{32}", run_id):
                self.run_ids.add(run_id)
                self.research_ids.add("optimization:" + run_id)

    def _optimization(self):
        rows = [(kind, path, row) for kind in ("optimization_run", "candidate_branch")
                for path, row in self._rows(self.records.root / kind)]
        owned = [(kind, path, row) for kind, path, row in rows
                 if row.get("run_id") in self.run_ids or row.get("research_id") in self.research_ids]
        sources = set()
        for kind, path, row in owned:
            self._family(path)
            if isinstance(row.get("research_id"), str):
                self.research_ids.add(row["research_id"])
            if isinstance(row.get("run_id"), str):
                self.run_ids.add(row["run_id"])
            if kind == "candidate_branch":
                self.branch_ids.add(row["branch_id"])
            sources.add(row.get("source_id"))
        for run_id in self.run_ids:
            if not re.fullmatch(r"[0-9a-f]{32}", run_id):
                raise ValueError("优化子分支归属无效")
            self.paths.update(FS.glob(self.records.root / "optimization", run_id + "_*"))
            self._session(run_id, run_id)
        other_sources = {row.get("source_id") for kind, path, row in rows if path not in self.paths}
        for source in sources - other_sources - {None}:
            path = self.records.path_for("optimization_source", source)
            self._family(path)
            # The snapshot has a fixed source identity, not a free-form evidence reference.
            self.paths.add(self.records.root / "optimization/snapshots" / (source + ".json"))

    def _evaluation_owned(self, row):
        origin = row.get("candidate_ref")
        return ((row.get("workflow") == "regular" and self._under(origin, self.batches))
                or (row.get("workflow") == "optimization" and origin in self.branch_ids))

    def _evaluations(self):
        for kind in ("candidate", "preferred"):
            for path, row in self._rows(self.records.root / kind):
                if self._evaluation_owned(row):
                    self.candidate_ids.add(path.stem)
                    self._family(path)
                    self.paths.add(self.records.root / "evaluation_history" / kind / path.stem)
            for path, row in self._rows(self.records.root / "evaluation_history" / kind, "*/*.json"):
                if self._evaluation_owned(row):
                    self.paths.add(path.parent)
        if self.candidate_ids:
            # This rebuildable cache combines studies; invalidation preserves canonical rows.
            self.paths.add(self.records.root / "pool_index.json")

    def _models(self):
        for research in self.research_ids:
            digest = hashlib.sha256(research.encode()).hexdigest()
            self.paths.add(self.root / "state/codex_threads" / digest)
            self._family(self.root / "state/logs/model_budget" / (digest + ".json"))
            self.paths.add(self.root / "state/logs/model_research" / (digest + ".invoke.lock"))
            session = research.rsplit(":", 1)[-1]
            if re.fullmatch(r"[0-9a-f]{32}", session):
                self._family(self.records.root / "iterations" / (session + ".json"))
        for directory in ("model_calls", "model_sessions", "model_usage_corrections"):
            for path, row in self._rows(self.root / "state/logs" / directory):
                if row.get("research_id") not in self.research_ids:
                    continue
                if directory == "model_calls" and path.name.endswith(".record.json"):
                    self.paths.update(FS.glob(path.parent, path.name.removesuffix(".record.json") + ".*.json"))
                else:
                    self._family(path)
        calls = list(self._rows(self.root / "state/logs/model_calls", "*.record.json"))
        for _, row in calls:
            research, role = row.get("research_id"), row.get("agent_role")
            if research in self.research_ids and isinstance(role, str) and role:
                digest = hashlib.sha256((research + ":role:" + role).encode()).hexdigest()
                self.paths.add(self.root / "state/codex_threads" / digest)
        owned_packs = {row.get("knowledge_pack_ref") for _, row in calls
                       if row.get("research_id") in self.research_ids}
        shared_packs = {row.get("knowledge_pack_ref") for _, row in calls
                        if row.get("research_id") not in self.research_ids}
        for ref in owned_packs - shared_packs - {None}:
            if self._under(ref, {self.root / "state/logs/knowledge_packs"}):
                self._family(FS.resolve(ref))

    def _event_owned(self, row):
        return (isinstance(row, dict) and (
            row.get("research_id") in self.research_ids
            or row.get("campaign_id") == self.campaign_id
            or self._under(row.get("batch_ref"), self.batches)))

    def _local_projections(self):
        self._case_ledgers()
        self._recoveries()
        for path, row in self._rows(self.root / "state/campaigns"):
            if self._event_owned(row):
                self._family(path)
        for path, row in self._rows(self.root / "state/platform/tag_plans", "*/*.json"):
            if self._under(row.get("request_ref"), self.sessions):
                self._family(path)
        for path, row in self._rows(self.root / "state/logs/workbench", "*.campaign.json"):
            if row == {"campaign_id": self.campaign_id}:
                self.paths.add(path)
        for path, row in self._rows(self.root / "state/logs/workbench", "*.launch.json"):
            if self._event_owned(row) or self._event_owned(row.get("outcome")):
                launch_id = path.name.removesuffix(".launch.json")
                self.paths.update(p for p in FS.glob(path.parent, launch_id + ".*")
                                  if not p.name.endswith(".lock"))
        for path, row in self._rows(self.records.root / "orchestration"):
            if self._event_owned(row.get("research_identity")):
                self._family(path)
                event = self.root / "state/logs/execution_events" / (path.stem + ".jsonl")
                self._family(event)
        # Mixed append-only model logs keep every unrelated row byte-for-byte.
        for path in FS.glob(self.root / "state/logs", "*.jsonl"):
            original = FS.path(path).read_bytes()
            kept = []
            for line in original.splitlines(keepends=True):
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError):
                    kept.append(line)
                    continue
                if not self._event_owned(row):
                    kept.append(line)
            updated = b"".join(kept)
            if updated != original:
                if updated:
                    self.replacements[path] = updated
                else:
                    self.paths.add(path)

    def _recoveries(self):
        root = self.records.root / "recoveries"
        for path in FS.rglob(root, "*.json"):
            row = read_json(path)
            if not isinstance(row, dict):
                continue
            target, workflow = row.get("target_ref"), row.get("workflow")
            if not isinstance(target, str):
                continue
            owned = (workflow == "regular" and self._under(target, self.batches)
                     or workflow == "optimization" and FS.resolve(target) in self.paths)
            if not owned:
                continue
            identity = fingerprint_json({"workflow": workflow, "target": target})
            journal = root / (identity + ".json")
            manual = path == root / "manual" / (identity + ".json")
            task_id = row.get("task_id")
            task_receipt = (isinstance(task_id, str) and re.fullmatch(r"[0-9a-f]{32}", task_id)
                            and path == root / "tasks" / (task_id + ".json"))
            if (path == journal or (manual or task_receipt)
                    and row.get("recovery_journal_ref") == str(journal)):
                self._family(path)

    def _replace_json(self, path, value):
        self.replacements[path] = json.dumps(value, ensure_ascii=False, indent=2,
                                             allow_nan=False).encode("utf-8")

    def _case_ledgers(self):
        removed_alphas, retained_alphas = set(), set()
        for path, row in self._rows(self.root / "runs/cases"):
            batches = row.get("batches", [])
            removed = [b for b in batches if self._under(b.get("batch"), self.batches)]
            kept = [b for b in batches if b not in removed]
            for batch in removed:
                removed_alphas.update(batch.get("alpha_ids", []))
            for batch in kept:
                retained_alphas.update(batch.get("alpha_ids", []))
            contenders = row.get("contenders", {})
            kept_contenders = {key: value for key, value in contenders.items()
                               if not self._under(value.get("batch"), self.batches)}
            removed_alphas.update(set(contenders) - set(kept_contenders))
            retained_alphas.update(kept_contenders)
            if removed or kept_contenders != contenders:
                if kept or kept_contenders:
                    self._replace_json(path, {**row, "batches": kept, "contenders": kept_contenders})
                else:
                    self._family(path)
        for _, row in self._rows(self.records.root / "candidate"):
            if not self._evaluation_owned(row) and row.get("alpha_id"):
                retained_alphas.add(row["alpha_id"])
        path = self.root / "runs/alpha_states.json"
        states = read_json(path)
        if isinstance(states, dict):
            kept = {key: value for key, value in states.items()
                    if key not in removed_alphas - retained_alphas}
            if kept != states:
                if kept:
                    self._replace_json(path, kept)
                else:
                    self.paths.add(path)

    def exclusive_workspace(self):
        """Prove there is no second top-level research before deleting the task tree."""
        campaigns = [p for p in FS.glob(self.path.parent, "*.json")
                     if re.fullmatch(r"[0-9a-f]{32}", p.stem)]
        if campaigns != [self.path]:
            return False
        for kind in ("super_run", "optimization_run", "candidate_branch"):
            if any(path not in self.paths for path in FS.glob(self.records.root / kind, "*.json")):
                return False
        for path, _ in self._rows(self.root / "runs", "*/*/*/*/*/batch_context.json"):
            if path.parent not in self.batches:
                return False
        return True

    def execute(self, *, root=None, key=None):
        LocalDeletionTransaction(root or self.root, self.paths,
                                 key=key or "research:unassigned:" + self.campaign_id,
                                 replacements=self.replacements).execute()
