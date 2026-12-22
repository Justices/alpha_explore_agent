
"""File-backed scalable Bloom filter for completed backtests."""
import hashlib
import json



class BacktestCacheError(RuntimeError):
    pass


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


class BacktestCache:
    """Compute the stable 64-bit key stored by the database admission service."""

    KEY_VERSION = 2

    @staticmethod
    def _scope_key(scope):
        if not isinstance(scope, dict):
            raise BacktestCacheError("backtest scope must be a JSON object")
        return {key: scope.get(key) for key in ("region", "universe", "delay")}

    @classmethod
    def fingerprint(cls, expression, dataset_id, scope, settings):
        if not isinstance(expression, str) or not expression.strip():
            raise BacktestCacheError("expression is required for backtest fingerprint")
        if not isinstance(dataset_id, str) or not dataset_id.strip():
            raise BacktestCacheError("Dataset ID is required for backtest fingerprint")
        if not isinstance(settings, dict):
            raise BacktestCacheError("simulation settings must be a JSON object")
        payload = {"key_version": cls.KEY_VERSION,
                   "expression": expression.strip(),
                   "dataset_id": dataset_id,
                   "scope": cls._scope_key(scope),
                   "settings": settings}
        try:
            encoded = _canonical(payload).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise BacktestCacheError(
                "simulation fingerprint contains non-JSON values") from exc
        digest = hashlib.blake2b(encoded, digest_size=8).digest()
        return int.from_bytes(digest, "big", signed=False)
