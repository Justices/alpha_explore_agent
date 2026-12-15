"""Admit expressions and record completed simulation fingerprints."""

from alpha_research.simulation.cache import BacktestCacheError
from alpha_research.workflows.regular.errors import ResearchError


class ResearchSimulationCache:
    def __init__(self, *, cache, gateway, batches):
        self.backtest_cache = cache
        self.gateway = gateway
        self.batches = batches

    def ensure_uncached(
        self, expressions, dataset_id, scope, settings, batch_dir, *, label
    ):
        """Reject repeated expressions and Bloom possible-hits before simulation."""
        seen = set()
        problems = []
        try:
            for expression in expressions:
                fingerprint = self.backtest_cache.fingerprint(
                    expression, dataset_id, scope, settings
                )
                if fingerprint in seen:
                    problems.append(
                        {
                            "expression": expression,
                            "reason": "duplicate in current batch",
                        }
                    )
                    continue
                seen.add(fingerprint)
                if self.backtest_cache.find(expression, dataset_id, scope, settings):
                    problems.append(
                        {
                            "expression": expression,
                            "reason": "Bloom maybe-hit; false positive possible",
                        }
                    )
        except BacktestCacheError as exc:
            reason = f"backtest cache lookup failed before {label}: {exc}"
            try:
                self.batches.void_batch(batch_dir, reason)
            except ResearchError as void_error:
                reason += f"; draft needs recovery: {void_error}"
            raise ResearchError(reason) from exc
        if not problems:
            check = getattr(self.gateway, "check_simulation_cache", None)
            if not callable(check):
                return
            try:
                check(expressions=expressions, settings=settings)
            except Exception as exc:
                problems.append({"expression": label, "reason": str(exc)})
            else:
                return
        summary = "; ".join(
            f"{item['expression']} ({item['reason']})" for item in problems
        )
        reason = f"backtest cache hit before {label}: {summary}"
        try:
            self.batches.void_batch(batch_dir, reason)
        except ResearchError as exc:
            raise ResearchError(f"{reason}; draft requires recovery: {exc}") from exc
        raise ResearchError(f"{reason}; draft marked VOID")

    def record_completed(self, expressions, dataset_id, scope, settings):
        records = [
            {
                "expression": expression,
                "dataset_id": dataset_id,
                "scope": scope,
                "settings": settings,
            }
            for expression in expressions
        ]
        try:
            self.backtest_cache.record_many(records)
        except BacktestCacheError as exc:
            raise ResearchError(
                f"completed backtest could not be cached: {exc}"
            ) from exc

    def record_probe_batch(self, dataset_id, scope, expressions, rows, settings):
        alpha_ids = [
            row.get("alpha_id")
            for row in rows
            if isinstance(row, dict)
            and isinstance(row.get("alpha_id"), str)
            and row["alpha_id"]
        ]
        if len(alpha_ids) != len(expressions) or len(set(alpha_ids)) != len(alpha_ids):
            raise ResearchError("diagnostic children unresolved; do not mark READ_BACK")
        self.record_completed(expressions, dataset_id, scope, settings)
