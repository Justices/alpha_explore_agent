"""Application boundary for one admitted CLI research execution."""
import sys

from alpha_research.application.composition import ResearchCompositionRoot
from alpha_research.application.research_execution import ResearchCommandExecutor
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.scope import ScopeDiscoveryError


class ResearchCommandApplication:
    def __init__(self, dependencies):
        self.composition = ResearchCompositionRoot(dependencies)
        self.executor = ResearchCommandExecutor()

    def run(self, args, root, identity, registry_path, registry_assignments, *, environment=None):
        resources = None
        exit_code = 2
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
            else:
                write_progress(f"研究已暂停，异常类型：{type(exc).__name__}")
            print(f"research paused: {exc}", file=sys.stderr)
        finally:
            if resources is not None:
                try:
                    resources.close()
                except Exception as exc:
                    print(f"research cleanup unresolved: {type(exc).__name__}", file=sys.stderr)
                    exit_code = exit_code or 1
        return exit_code
