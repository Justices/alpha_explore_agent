"""Translate explicit application outcomes. Database diagnostics stay on the server."""


def database_failure(exc):
    code, message = {
        "DATABASE_NOT_CONFIGURED": (503, "未配置 PostgreSQL 研究库连接"),
        "DATABASE_ACCESS_DENIED": (403, "当前工作台未获此操作权限"),
        "TRANSPORT_CONFLICT": (409, "同一尝试的传输证据互相矛盾，已冻结新授权，请核对原请求"),
        "RECOVERY_AUTHORIZATION_REQUIRED": (428, "需要针对原批次、成员和步骤的完整授权"),
        "RECOVERY_TARGET_CHANGED": (409, "原批次或成员状态已变化，请重新读取任务"),
        "TARGET_CHANGED": (409, "操作目标已变化，请重新读取原任务"),
        "EVIDENCE_UNAVAILABLE": (409, "原始证据不完整，操作仍待核对"),
        "OPERATION_NOT_FOUND": (404, "暂未查到原操作回执，请保留原操作号"),
        "COMMIT_UNKNOWN": (503, "提交结果未知，请按原操作号核对，勿重复提交"),
        "PAGE_CHANGED": (409, "列表已更新，请从第一页重新查询"),
        "TASK_NOT_FOUND": (404, "找不到任务"),
        "CATALOG_NOT_CURRENT": (409, "目录尚未拉取或已过期，请刷新平台目录"),
        "CATALOG_NOT_FOUND": (404, "没有当前范围的目录，请先刷新上级目录"),
        "ACCOUNT_RUNTIME_BUSY": (409, "另一调度器持有账号，任务仍在数据库队列中"),
        "OPERATION_CONFLICT": (409, "该操作号已有不同请求，请核对原回执"),
        "DUPLICATE_RESEARCH": (409, "已有相同参数的研究，本次未新建任务。"),
        "DUPLICATE_TARGET_CHANGED": (409, "原确认的任务已删除或参数不匹配，本次未新建任务。请重新核对。"),
        "PRECONDITION_REQUIRED": (428, "缺少操作号或原版本，请刷新后重新确认"),
        "CAPACITY_WAIT": (409, "账号容量尚不可用，请核对队列"),
        "RUNTIME_UNCONFIRMED": (409, "原执行者尚未确认退出，请核对原代次"),
        "TASK_CHANGED": (409, "任务版本已变化，请刷新后核对"),
        "TASK_REJECTED": (409, "任务状态或证据不允许该操作"),
        "EVIDENCE_NOT_FOUND": (404, "找不到可导出的原件"),
    }.get(exc.code, (503, "研究库暂不可用，请检查服务配置和连接"))
    payload = {"error": message, "code": exc.code}
    if exc.code == "DUPLICATE_RESEARCH":
        payload.update(exc.recovery_details(), accepted=False)
    if exc.code == "TRANSPORT_CONFLICT" and isinstance(getattr(exc, "conflict_id", None), str):
        payload["conflict_id"] = exc.conflict_id
    return code, payload
