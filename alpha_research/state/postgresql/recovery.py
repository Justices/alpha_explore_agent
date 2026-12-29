"""Offline PostgreSQL rehearsal with a consistent archive and no service activation."""

import os
import subprocess
from time import monotonic

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.paths import expand_path

from .deployment import inspect_schema
from .migration import capture, isolated_target, readonly_snapshot, verify_restore
from .pool import transaction, utility_environment
from .sql import inventory, migration
from .upgrade import REVISION_TWO


def _restore_stream(source, destination, *, binaries, exported, timeout):
    root = expand_path(binaries).resolve(strict=True)
    suffix = ".exe" if os.name == "nt" else ""
    dump = [str(root.joinpath("pg_dump" + suffix)), "--no-password", "--format=custom",
            "--schema=ar", "--strict-names", "--snapshot=" + exported]
    restore = [str(root.joinpath("pg_restore" + suffix)), "--no-password", "--exit-on-error",
               "--single-transaction", "--dbname", destination.info.dbname]
    if "=" in destination.info.dbname or "://" in destination.info.dbname:
        raise ValueError("Unexpected archive database")
    options = dict(stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    # Stream a full ar schema archive, including post-data triggers, FKs, views, grants and
    # function bodies. The endpoint registry and independent authority never enter the archive.
    with subprocess.Popen(dump, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          env=utility_environment(source), **options) as writer:
        try:
            with subprocess.Popen(restore, stdin=writer.stdout, stdout=subprocess.DEVNULL,
                                  env=utility_environment(destination), **options) as reader:
                writer.stdout.close()
                try:
                    if reader.wait(timeout=timeout) or writer.wait(timeout=timeout):
                        raise RuntimeError("Archive or restore failed")
                except BaseException:
                    reader.kill()
                    raise
        except BaseException:
            writer.kill()
            raise


def _isolate(destination, origin):
    """Commit the ordinary-login fence before starting a separate restore process."""
    if inspect_schema(destination)["state"] != "fresh":
        raise ValueError("Restore target must be empty")
    with transaction(destination, readonly=False) as target:
        target.run(inventory.PIN_FORMAT)
        target.run(inventory.ADMIN_LOCK)
        endpoint = target.one(inventory.PHYSICAL)[0]
        if endpoint[0] == origin[0]:
            raise ValueError("Restore requires a separately named instance")
        if (not target.one(inventory.PRIMARY)[0] or target.one(inventory.REHEARSAL)[0]
                or not target.one(inventory.EMPTY_TARGET)[0]
                or target.one(inventory.ACTIVE_USERS)[0]):
            raise ValueError("Restore target must be a dedicated empty primary without clients")
        target.run(inventory.RESTRICT_TARGET)
        if not target.one(inventory.ISOLATED)[0]:
            raise ValueError("Restore target permits other logins")
        target.run(inventory.MARK_REHEARSAL)
        target.run(inventory.RECORD_ORIGIN, (fingerprint_json(origin),))
    # A backend may have connected just before REVOKE committed.
    with readonly_snapshot(destination) as target:
        if not isolated_target(target, fingerprint_json(origin)) or not target.one(inventory.EMPTY_TARGET)[0]:
            raise ValueError("Restore target isolation not confirmed")


def rehearse(source, destination, *, binaries, size=128, timeout=900):
    """Only a separate empty database may receive the archive. No --clean or in-place retry."""
    status = inspect_schema(source)
    if status.get("revision") == 2:
        # A source approved for the previous release can supply a backup for
        # upgrade. Its old target cannot authorize a current runtime session.
        status = inspect_schema(source, expected_revision=2)
        approved = [{"name": name, "sha256": digest} for name, digest in REVISION_TWO.items()]
        if status["state"] != "active" or status["scripts"] != approved:
            raise ValueError("Unverified revision two registration")
    elif status["state"] not in ("active", "inspection", "unregistered"):
        raise ValueError("Source unavailable or release has drifted")
    start = monotonic()
    with readonly_snapshot(source) as queries:
        if queries.one(inventory.REHEARSAL)[0]:
            raise ValueError("A rehearsal database cannot be an upgrade source")
        exported, = queries.one(migration.EXPORTED)
        baseline = capture(queries, size=size)
        _isolate(destination, queries.one(inventory.PHYSICAL)[0])
        _restore_stream(source, destination, binaries=binaries, exported=exported, timeout=timeout)
    duration = monotonic() - start
    result = verify_restore(source, destination, baseline)
    return {**result,
            "archive_seconds": round(duration, 3), "verification_seconds": round(monotonic() - start - duration, 3)}
