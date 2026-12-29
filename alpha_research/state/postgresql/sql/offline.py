"""PostgreSQL statements for offline."""

from . import Statement


READ_CHECKPOINT = Statement("SELECT ar.offline_checkpoint(%s,%s,%s,NULL,NULL) AS result")
SAVE_CHECKPOINT = Statement("SELECT ar.offline_checkpoint(%s,%s,%s,%s,%s) AS result")
