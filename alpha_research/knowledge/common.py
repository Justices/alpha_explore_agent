"""Shared contracts and deterministic helpers for the knowledge domain."""
import hashlib
import re


class KnowledgeError(RuntimeError):
    pass


VALIDITY = {"valid", "void", "falsified", "pending"}
CORE_TAGS = ("dataset_id", "mechanism", "failure_signature", "field_generation")

def knowledge_digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def rule_document(name: str, raw: bytes) -> dict:
    text = raw.decode("utf-8-sig")
    match = re.search(r"20\d{2}-\d{2}-\d{2}", text[:6000])
    return {"name": name, "sha256": knowledge_digest(raw), "date": match.group(0) if match else "unknown", "text": text}


def knowledge_tokens(text: str):
    text = str(text).casefold()
    tokens = re.findall(r"[a-z0-9_]+", text)
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        tokens.extend(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return tokens
