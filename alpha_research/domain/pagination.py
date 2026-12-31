"""Shared pagination and search validation for local and persisted projections."""


def validate_page(page, page_size):
    if type(page) is not int or page < 1:
        raise ValueError("页码必须是正整数")
    if type(page_size) is not int or not 1 <= page_size <= 100:
        raise ValueError("每页条数必须在 1 到 100 之间")


def page_rows(rows, *, page=1, page_size=20):
    """Slice after authoritative filtering and ordering; no fabricated totals."""
    validate_page(page, page_size)
    total = len(rows)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, total_pages)
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": total,
            "page": page, "page_size": page_size, "total_pages": total_pages}


def validate_search(q, direction):
    if not isinstance(q, str) or len(q) > 200 or direction not in {"asc", "desc"}:
        raise ValueError("列表搜索或排序方向无效")
    return q.strip().casefold()


def matches_query(row, needle, keys):
    return not needle or any(needle in str(row.get(key) or "").casefold() for key in keys)
