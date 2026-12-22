from datetime import timedelta

from alpha_research.state.fingerprint import fingerprint_json

CATALOG_TTL = timedelta(days=7)

_digest = fingerprint_json
