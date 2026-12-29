"""PostgreSQL statements for model calls."""

from . import Statement


RESERVE_MODEL_DECISION = Statement(
    "SELECT ar.reserve_model_decision(%s,%s,%s::jsonb,%s,%s,%s,%s::text[],%s::bytea) AS result"
)
SETTLE_MODEL_DECISION = Statement("SELECT ar.settle_model_decision(%s,%s,%s::jsonb,%s::bytea,%s) AS result")
ADOPT_ATTRIBUTION = Statement("SELECT ar.adopt_attribution(%s,%s,%s::jsonb) AS result")
CORRECT_USAGE = Statement("SELECT ar.correct_usage(%s,%s,%s) AS result")
READ_MODEL_DECISION = Statement("SELECT ar.read_model_decision(%s,%s,%s::jsonb) AS result")
PROFILE_DECISION = Statement("SELECT ar.profile_decision(%s,%s,%s,%s,%s) AS result")
MODEL_RECEIPT = Statement("SELECT ar.model_receipt(%s,%s,%s,%s,%s) AS result")
LOOKUP_MODEL_TICKET = Statement("SELECT ar.lookup_model_ticket(%s,%s,%s,%s) AS result")
