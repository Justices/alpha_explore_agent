"""Pure Dataset catalog identity and Category matching rules."""


class CatalogVersionChanged(ValueError):
    """A pinned directory or its classification can no longer serve this page."""


def dataset_category(value):
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        return value.get("id") or value.get("name")
    return None


def category_matches(value, expected):
    labels = (value.get("id"), value.get("name")) if isinstance(value, dict) else (value,)
    return isinstance(expected, str) and any(
        isinstance(label, str) and label.strip().casefold() == expected.strip().casefold()
        for label in labels
    )
