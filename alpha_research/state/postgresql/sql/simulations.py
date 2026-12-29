"""PostgreSQL statements for simulations."""

from . import Statement


DISPATCH_CONTEXT = Statement("SELECT ar.dispatch_context(%s,%s,%s::jsonb,%s,%s) AS result")
CLAIM_PROBE = Statement("SELECT ar.claim_probe(%s,%s,%s::jsonb,%s,%s,%s,%s::jsonb) AS result")
CLOSE_PROBE = Statement("SELECT ar.close_probe(%s,%s,%s::uuid,%s) AS result")
PUBLISH_UNIT = Statement("SELECT ar.publish_unit(%s,%s,%s::jsonb,%s) AS result")
PREPARE_GROUP = Statement("SELECT ar.prepare_group(%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s) AS result")
READ_GROUP = Statement("SELECT ar.read_group(%s,%s,%s,%s) AS result")
ADMIT_GROUP = Statement("SELECT ar.admit_group(%s,%s,%s::jsonb,%s::jsonb,%s::uuid) AS result")
MARK_GROUP = Statement("SELECT ar.mark_group(%s,%s,%s::jsonb,%s::jsonb) AS result")
UNSENT_GROUP = Statement("SELECT ar.unsent_group(%s,%s,%s::jsonb,%s::jsonb,%s::jsonb) AS result")
RETAIN_GROUP_ACK = Statement("SELECT ar.retain_group_ack(%s,%s,%s::jsonb,%s::jsonb,%s,%s::integer) AS result")
ACCEPT_GROUP_RECEIPT = Statement("SELECT ar.accept_group_receipt(%s,%s,%s::jsonb,%s) AS result")
SETTLE_GROUP = Statement("SELECT ar.settle_group(%s,%s,%s::jsonb,%s) AS result")
COMMIT_GROUP_RESULTS = Statement("SELECT ar.commit_group_results(%s,%s,%s::jsonb,%s) AS result")
RECORD_GROUP_TAGS = Statement("SELECT ar.record_group_tags(%s,%s,%s::jsonb,%s) AS result")
BEGIN_GROUP_TAGS = Statement("SELECT ar.begin_group_tags(%s,%s,%s::jsonb,%s::jsonb,%s) AS result")
RECOVERY_TARGETS = Statement("SELECT ar.recovery_targets(%s,%s,%s::jsonb) AS result")
DISPOSE = Statement("SELECT ar.dispose_group(%s,%s,%s::jsonb) AS result")
SETTLE_DISPOSED = Statement("SELECT ar.settle_disposed_batches(%s,%s,%s::jsonb) AS result")
OBSERVE_ORIGINAL = Statement("SELECT ar.observe_original(%s,%s,%s::jsonb,%s,%s::bytea) AS result")
