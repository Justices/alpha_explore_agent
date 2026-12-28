"""Shared contracts and deterministic helpers for the knowledge domain."""
import hashlib
import re


class KnowledgeError(RuntimeError):
    pass


VALIDITY = {"valid", "void", "falsified", "pending"}
CORE_TAGS = ("dataset_id", "mechanism", "failure_signature", "field_generation")

def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _document_date(text: str) -> str:
    match = re.search(r"20\d{2}-\d{2}-\d{2}", text[:6000])
    return match.group(0) if match else "unknown"


def _matches_preconditions(expected, observed):
    """Match an exact nested subset; missing facts never satisfy a condition."""
    if isinstance(expected, dict):
        return (isinstance(observed, dict) and
                all(key in observed and _matches_preconditions(value, observed[key])
                    for key, value in expected.items()))
    return expected == observed


def _tokens(text: str):
    text = str(text).casefold()
    tokens = re.findall(r"[a-z0-9_]+", text)
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        tokens.extend(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return tokens
