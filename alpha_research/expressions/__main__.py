"""Validate expressions against account-bound PostgreSQL catalogs."""

import argparse
import json
import sys

from alpha_research.expressions.validator import field_catalog, regular_operator_names, validate


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("check", "batch"):
        p = sub.add_parser(name)
        p.add_argument("target", help="expression (check) or JSON array (batch)")
        p.add_argument("--dataset", required=True)
        p.add_argument("--region", required=True)
        p.add_argument("--delay", type=int, required=True)
        p.add_argument("--universe", required=True)
        p.add_argument("--allow-field-diff-ratio", action="store_true")
        p.add_argument("--reason", default="")
        p.add_argument("--ppa", action="store_true", help="apply PPA structural limits")
        p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    from alpha_research.application.catalog_composition import open_catalog_queries
    from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError

    try:
        exprs = [args.target] if args.mode == "check" else json.loads(args.target)
        if not isinstance(exprs, list) or not exprs or not all(isinstance(e, str) and e.strip() for e in exprs):
            raise ValueError("invalid batch")
        key = CatalogKey("fields", args.region, args.delay, args.universe, args.dataset)
        with open_catalog_queries() as reader:
            catalog = field_catalog(reader.document(key)[1][key.rows_key])
            op_key = CatalogKey("operators")
            operators = regular_operator_names(reader.document(op_key)[1][op_key.rows_key])
        if not catalog or not operators:
            raise ValueError("empty catalog")
    except (ValueError, KeyError, CatalogStorageError):
        print("Invalid input or current PostgreSQL catalogs unavailable", file=sys.stderr)
        return 2

    any_reject = False
    for expr in exprs:
        res = validate(expr, args.dataset, catalog, operators,
                       args.allow_field_diff_ratio, args.reason, ppa=args.ppa)
        any_reject |= res["verdict"] == "REJECT"
        if args.json:
            print(json.dumps({"expression": expr, **res}, ensure_ascii=False))
        else:
            mark = "PASS  " if res["verdict"] == "PASS" else "REJECT"
            print(f"[{mark}] ops={res['operator_count']} "
                  f"fields={res['fields']}\n        {expr}")
            for e in res["errors"]:
                print(f"        ERROR {e['code']}: {e['message']}")
            for w in res["warnings"]:
                print(f"        warn  {w['code']}: {w['message']}")
    return 1 if any_reject else 0


if __name__ == "__main__":
    sys.exit(main())
