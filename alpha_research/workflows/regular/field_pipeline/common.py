"""Shared constants and deterministic helpers for the Regular field pipeline."""
import hashlib
import os

from alpha_research.workflows.regular.errors import ResearchError


MAX_SLOTS = 8
GROUP_SIZE = 8


def research_slots(value=None):
    raw = os.environ.get("ALPHA_SIMULATION_SLOTS", "8") if value is None else str(value)
    if raw not in {str(i) for i in range(1, MAX_SLOTS + 1)}:
        raise ResearchError("ALPHA_SIMULATION_SLOTS must be an integer from 1 to 8")
    return int(raw)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
