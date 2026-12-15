"""Persist one execution session with immutable identity and revision checks."""

from dataclasses import replace
from pathlib import Path

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock


class SessionRepository:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()

    def path_for(self, execution_id):
        if len(execution_id) != 32 or any(
            c not in "0123456789abcdef" for c in execution_id
        ):
            raise ValueError("invalid execution ID")
        path = self.directory / (execution_id + ".json")
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("execution session path is symlinked")
        return path

    def save_policy(self, policy):
        path = self.directory / (policy.sha256 + ".policy.json")
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("execution policy path is symlinked")
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists():
                if (
                    fingerprint_json(read_strict_object(path, "execution policy"))
                    != policy.sha256
                ):
                    raise ValueError("execution policy evidence changed")
            else:
                atomic_write_json(path, policy.configuration)
        return path

    def save(self, session):
        path = self.path_for(session.identity.execution_id)
        record = session.to_record()
        with SingleWriterLock(path.with_suffix(".lock")):
            if path.exists():
                previous = read_strict_object(path, "execution session")
                prior_revision = previous.pop("revision", None)
                if (
                    prior_revision != fingerprint_json(previous)
                    or prior_revision != session.revision
                ):
                    raise ValueError("execution session revision changed")
                for key in (
                    "execution_id",
                    "research_id",
                    "task_id",
                    "launch_id",
                    "runtime_id",
                    "workspace",
                    "request",
                    "policy_sha256",
                    "policy_ref",
                    "slots",
                ):
                    if previous.get(key) != record[key]:
                        raise ValueError("execution session identity changed")
            elif session.revision is not None:
                raise ValueError("execution session disappeared")
            record.pop("revision")
            revision = fingerprint_json(record)
            atomic_write_json(path, {**record, "revision": revision})
        return replace(session, revision=revision)
