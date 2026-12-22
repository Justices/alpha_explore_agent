"""Thin CLI adapter. Never expose DSNs, provider messages, or historical inputs."""

from dataclasses import asdict
from datetime import date
import json
import sys
from uuid import UUID

from alpha_research.application.catalog_composition import (
    open_catalog_queries, refresh_platform_catalog,
)
from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError, CatalogVersion
from alpha_research.domain.platform_failures import CatalogRateLimitError
from alpha_research.integrations.brain.catalog_error_codes import classify_catalog_failure


def _encode(value):
    if isinstance(value, CatalogVersion):
        return asdict(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError("invalid catalog result")


def run_catalog_command(args):
    try:
        key = CatalogKey(args.kind, args.region, args.delay, args.universe, args.dataset_id)
        if args.command == "db-catalog":
            with open_catalog_queries() as reader:
                result = reader.read_current(key, limit=args.limit, offset=args.offset)
        elif args.command == "db-catalog-refresh" and args.allow_brain_read:
            result = refresh_platform_catalog(key)
        else:
            raise CatalogStorageError("CATALOG_COMMAND_DENIED")
        print(json.dumps(result, default=_encode, ensure_ascii=False, allow_nan=False))
        return 0
    except CatalogStorageError as exc:
        error = {"error": exc.code, "sqlstate": exc.sqlstate}
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        error = {"error": classify_catalog_failure(exc)}
        if isinstance(exc, CatalogRateLimitError):
            error["retry_after_seconds"] = exc.retry_after_seconds
    print(json.dumps(error), file=sys.stderr)
    return 2
