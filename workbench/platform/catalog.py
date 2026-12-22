from alpha_research.application.queries.pagination import page_rows, validate_page, validate_search, matches_query

def dataset_page(result, *, page=1, page_size=20, q="", direction="asc"):
    """Page a verified directory, keeping compact membership options separate."""
    validate_page(page, page_size)
    needle = validate_search(q, direction)
    rows = result["datasets"]
    filtered = [row for row in rows if matches_query(row, needle, ("id", "name", "categories"))]
    filtered.sort(key=lambda row: row["id"], reverse=direction == "desc")
    # Complete is the original platform completeness, not page completeness.
    # The full row directory stays in the shared catalog; only compact IDs/names
    # travel for selectors which must still validate all eligible members.
    options = [{"id": row["id"], "name": row.get("name")} for row in rows]
    return {**{key: value for key, value in result.items() if key != "datasets"},
            **page_rows(filtered, page=page, page_size=page_size), "datasets": options,
            "count_is_partial": result["complete"] is not True}
