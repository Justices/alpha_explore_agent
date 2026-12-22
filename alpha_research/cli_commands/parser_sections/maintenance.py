"""Status, execution trace and maintenance command argument definitions."""
from alpha_research.domain.catalog_storage import CATALOG_KINDS
from alpha_research.domain.task_execution import DATABASE_REPORTS

def register_maintenance_commands(sub):
    task = sub.add_parser("db-task", allow_abbrev=False, help="只读查看 PostgreSQL 任务、当前代次及批次")
    selector = task.add_mutually_exclusive_group(required=True)
    selector.add_argument("--task-id")
    selector.add_argument("--report", choices=DATABASE_REPORTS, help="分页查询本项目数据库记录")
    selector.add_argument("--waiting", action="store_true", help="仅列出等待预约的任务")
    detail = task.add_mutually_exclusive_group()
    detail.add_argument("--batches", action="store_true", help="按尝试顺序查看批次和 Dataset 额度")
    detail.add_argument("--model-usage", action="store_true", help="查看模型调用和用量汇总")
    task.add_argument("--offset", type=int, default=0)
    task.add_argument("--limit", type=int, default=50)
    for command, label in (
        ("db-catalog", "只读查询 PostgreSQL 当前目录，无平台请求"),
        ("db-catalog-refresh", "从 BRAIN 刷新 PostgreSQL 的一个完整目录"),
    ):
        catalog = sub.add_parser(command, allow_abbrev=False, help=label)
        catalog.add_argument("kind", choices=CATALOG_KINDS)
        catalog.add_argument("--region")
        catalog.add_argument("--delay", type=int, choices=(0, 1))
        catalog.add_argument("--universe")
        catalog.add_argument("--dataset-id")
        if command == "db-catalog":
            catalog.add_argument("--limit", type=int, default=100)
            catalog.add_argument("--offset", type=int, default=0)
        elif command == "db-catalog-refresh":
            catalog.add_argument("--allow-brain-read", action="store_true")
    sub.add_parser("status", help="查看数据库账号状态和队列")
    for command in ("stop", "resume"):
        control = sub.add_parser(command)
        control.add_argument("--task-id")
    sub.add_parser("resume-queue", help="显式恢复 PostgreSQL 等待队列")
