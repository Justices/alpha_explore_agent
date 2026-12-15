"""Application boundary for one admitted CLI research execution."""
from alpha_research.observability import get_logger, failure_detail

logger = get_logger(__name__)

from alpha_research.application.composition import (
    ResearchCompositionRoot, AdmittedModelProfileChanged,
)
from alpha_research.application.research_execution import ResearchCommandExecutor
from alpha_research.progress import write_progress
from alpha_research.domain.research_contract import IncompatibleResearchTaskError
from alpha_research.workflows.regular.scope import ScopeDiscoveryError


class ResearchCommandApplication:
    def __init__(self, dependencies):
        self.composition = ResearchCompositionRoot(dependencies)
        self.executor = ResearchCommandExecutor()

    def run(self, args, root, identity, registry_path, registry_assignments, *, environment=None):
        resources = None
        exit_code = 2
        logger.info("研究执行开始 command=%s", getattr(args, "command", "-"))
        try:
            resources = self.composition.open(
                args, root, identity, registry_path, registry_assignments, environment=environment)
            exit_code = 1
            write_progress("正在启动 BRAIN 连接")
            resources.start()
            exit_code = self.executor.execute(args, resources)
        except Exception as exc:
            if isinstance(exc, ScopeDiscoveryError):
                write_progress(f"研究范围核验失败 · {exc}")
            elif isinstance(exc, IncompatibleResearchTaskError):
                write_progress(str(exc))
            elif isinstance(exc, AdmittedModelProfileChanged):
                write_progress(
                    "研究已暂停 · MODEL_PROFILE_CHANGED：模型或角色路由配置与原任务不一致，"
                    "；请创建新任务，保留原任务及回测证据"
                )
            else:
                write_progress(f"研究已暂停，异常类型：{type(exc).__name__}")
            logger.error("research paused error=%s", failure_detail(exc))
        finally:
            if resources is not None:
                try:
                    resources.close()
                except Exception as exc:
                    logger.error("research cleanup unresolved error=%s", failure_detail(exc))
                    exit_code = exit_code or 1
        logger.info("研究执行结束 exit_code=%s", exit_code)
        return exit_code
