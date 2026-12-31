"""Owner-only, read-only metadata projections across accounts."""

from . import Statement


ACCOUNTS = Statement("SELECT account_id, reconciled, stop_requested FROM ar.platform_account ORDER BY account_id")
PARENTS = Statement("""
    SELECT dataset_key,name,category_id,category_name,subcategory_id,subcategory_name,fields_parent_sha
    FROM ar.platform_dataset
""")
QUEUED = Statement("""
    SELECT l.account_id,t.project_id,l.task_id,l.launch_id
    FROM ar.task_execution l JOIN ar.research_task t USING(account_id,task_id)
    WHERE l.status='queued' ORDER BY l.account_id,l.created_at,l.task_id COLLATE "C"
""")
