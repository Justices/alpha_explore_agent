import re

_VERSION = 2

_INDEX_VERSION = 2

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_STAGED = "STAGED_NO_DISPATCH"

_RECONCILE = "RECONCILIATION_REQUIRED"
