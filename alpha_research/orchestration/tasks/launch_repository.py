"""Canonical launch manifests and read-only process evidence projections."""

import json
import re
from pathlib import Path

from alpha_research.integrations.process.observation import ProcessObserver
from alpha_research.simulation.evidence_scan import inspect_local_platform_evidence
from alpha_research.state.launch_lifecycle import lifecycle_paths
from alpha_research.state.store import atomic_write_json


class LaunchRepository:
    def __init__(self, directory):
        self.directory = Path(directory)

    def path(self, launch_id):
        return lifecycle_paths(self.directory, launch_id)[0]

    def save(self, launch_id, manifest):
        path = self.path(launch_id)
        if self.directory.is_symlink() or path.is_symlink():
            raise ValueError("unsafe launch manifest path")
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {**manifest, "schema_version": 1, "launch_id": launch_id}
        atomic_write_json(path, payload)
        return payload

    def history(self, limit=50):
        if self.directory.is_symlink():
            raise ValueError("unsafe launch history directory")
        if not self.directory.exists():
            return []
        if not self.directory.is_dir():
            raise ValueError("invalid launch history directory")
        records = []
        for path in self.directory.glob("*.launch.json"):
            launch_id = path.name[: -len(".launch.json")]
            self.path(launch_id)
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > 1024 * 1024
            ):
                raise ValueError("invalid launch manifest file")
            row = json.loads(path.read_text(encoding="utf-8"))
            if (
                not isinstance(row, dict)
                or row.get("schema_version") != 1
                or row.get("launch_id") != launch_id
                or row.get("status")
                not in (
                    "queued",
                    "starting",
                    "running",
                    "exited",
                    "failed",
                    "execution_unknown",
                    "cancelled",
                    "superseded",
                )
            ):
                raise ValueError("invalid launch manifest identity or schema")
            records.append((path.stat().st_mtime_ns, row))
        records.sort(key=lambda item: (item[0], item[1]["launch_id"]), reverse=True)
        return [row for _, row in (records if limit is None else records[:limit])]

    def observe(self, item, *, execution_lock=None):
        workspace = self.directory.parents[2]
        observed = ProcessObserver().inspect(
            workspace,
            item["launch_id"],
            workflow=item.get("workflow"),
            execution_lock=execution_lock,
        )
        platform = inspect_local_platform_evidence(workspace)
        return {**item, **(observed.get("outcome") or {}), **observed, **platform}

    def current(self):
        """Project unresolved generations; never reconcile or persist on read."""
        try:
            history = self.history(limit=None)
        except (OSError, ValueError, TypeError, KeyError):
            return {
                "status": "execution_unknown",
                "manifest_history_unreadable": True,
                "recovery_required": True,
            }
        observed = [
            self.observe(item)
            if item["status"] in ("starting", "running", "execution_unknown")
            else item
            for item in history
        ]
        unresolved = [
            item
            for item in observed
            if item["status"] in ("running", "execution_unknown")
        ]
        return (
            unresolved[-1]
            if unresolved
            else observed[0]
            if observed
            else {"status": "idle"}
        )
