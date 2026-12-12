"""Bounded read-only progress projection."""

import json
import os

from alpha_research.progress import pipeline_stage


def recent_progress(path):
    try:
        if path.is_symlink() or not path.is_file():
            return []
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 65536))
            lines = stream.read(65536).splitlines()
    except OSError:
        return []
    events = []
    for line in lines[-60:]:
        try:
            event = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if (
            isinstance(event, dict)
            and isinstance(event.get("time"), str)
            and isinstance(event.get("message"), str)
        ):
            events.append(event)
    return events


def latest_pipeline_stages(events):
    """Latest observed stage records in the bounded launch-log window."""
    stages = {}
    for event in events:
        stage = pipeline_stage(phase=event.get("phase"), metrics=event.get("metrics"),
                               workflow=event.get("workflow"))
        if "phase" in stage:
            stages[stage["phase"]] = {"time": event["time"], **stage}
    return stages
