def _collect_values(value, target_key):
    found = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key == target_key and isinstance(child, str) and child:
                found.add(child)
            found.update(_collect_values(child, target_key))
    elif isinstance(value, list):
        for child in value:
            found.update(_collect_values(child, target_key))
    return found

def _collect_references(value):
    refs = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key.endswith("_ref") and isinstance(child, str):
                refs.add(child)
            refs.update(_collect_references(child))
    elif isinstance(value, list):
        for child in value:
            refs.update(_collect_references(child))
    return refs
