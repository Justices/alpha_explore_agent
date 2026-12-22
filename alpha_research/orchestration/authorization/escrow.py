import re

_SCHEMA = 1

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_HEX64 = re.compile(r"[0-9a-f]{64}\Z")

_PREPARED = "PREDISPATCH_ESCROW_NOT_EXECUTABLE"

_RECONCILE = "RECONCILIATION_REQUIRED"
