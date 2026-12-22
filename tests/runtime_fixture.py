"""Small driver resource boundary, with no task or filesystem capabilities."""
from types import SimpleNamespace


def query_resources(runtime):
    return SimpleNamespace(runtime=runtime, close=runtime.close)
