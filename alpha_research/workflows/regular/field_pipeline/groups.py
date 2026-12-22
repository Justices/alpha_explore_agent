import hashlib

def group_child_path(batch, index):
    """One deterministic child identity for execution, recovery and read-only views."""
    suffix = hashlib.sha256(f"{batch.name}:{index}".encode()).hexdigest()[:8]
    return batch / "execution" / f"{batch.name[:-8]}{suffix}"
