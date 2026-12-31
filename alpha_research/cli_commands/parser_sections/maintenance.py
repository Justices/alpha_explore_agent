"""Status, execution trace and maintenance command argument definitions."""
from alpha_research.domain.catalog_storage import CATALOG_KINDS
from alpha_research.domain.task_execution import DATABASE_REPORTS

def register_maintenance_commands(sub):
    sub.add_parser("sync-backtest-cache", allow_abbrev=False,
                   help="只读同步当前 BRAIN 账号的 IS 和 OS 历史，登记已完成的 Regular 回测指纹")
    for name in ("abandon-group", "settle-probe"):
        command = sub.add_parser(name, allow_abbrev=False, help="依据原任务和回测组回执处置，禁止重新派发")
        command.add_argument("--request", required=True, help="包含操作号、原代次与修订的 JSON")
    settle = sub.add_parser("settle-batch", allow_abbrev=False, help="按原处置回执单独结批")
    settle.add_argument("--task-id", required=True)
    settle.add_argument("--operation-id", required=True)
    task = sub.add_parser("db-task", allow_abbrev=False, help="只读查看 PostgreSQL 任务、当前代次及批次")
    selector = task.add_mutually_exclusive_group(required=True)
    selector.add_argument("--task-id")
    selector.add_argument("--operation-id", help="按原文查首次受理回执")
    selector.add_argument("--queue-operation-id", help="按原号查账号控制回执")
    receipt = task.add_mutually_exclusive_group()
    receipt.add_argument("--action-id", help="配合任务号查询续作回执")
    receipt.add_argument("--disposition-id", help="配合任务号查询处置回执和结批状态")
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
        control.add_argument("--operation-id")
        control.add_argument("--expected-queue-revision", type=int)
        if command == "resume":
            control.add_argument("--action-id")
            control.add_argument("--expected-launch-id")
            control.add_argument("--expected-revision")
    queue = sub.add_parser("resume-queue", help="解除指定版本的暂停并检查本项目队列")
    queue.add_argument("--operation-id", required=True)
    queue.add_argument("--expected-queue-revision", type=int, required=True)
    sub.add_parser("check-queue", help="仅检查本项目已获准的队列，不解除暂停")
