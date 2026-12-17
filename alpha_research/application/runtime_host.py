"""Own the shared account transport and its single research task supervisor."""

import argparse
import os
from pathlib import Path
from threading import Event

from alpha_research.application.task_composition import build_task_application
from alpha_research.application.task_control import TaskControlEndpoint
from alpha_research.application.task_admission import TaskConnectionAdmission
from alpha_research.application.cognition_evidence import CognitionEvidence
from alpha_research.knowledge.cognition_hints import CognitionHints
from alpha_research.knowledge.feedback_hints import FeedbackHints
from alpha_research.knowledge.native_feedback_hints import NativeFeedbackHints
from alpha_research.application.feedback_evidence import ReviewedFeedbackEvidence
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.integrations.brain.platform_catalog import PlatformCatalog
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.integrations.brain.service import running_service
from alpha_research.observability import configure_logging, get_logger, failure_detail

logger = get_logger("alpha_research.application.runtime_host")


class ResearchServiceHost:
    def __init__(
        self,
        *,
        root,
        arguments,
        project,
        credentials=None,
        launcher=None,
        transport=None,
        restore_waiting=True,
    ):
        self.root = Path(root).resolve()
        self.arguments = tuple(arguments)
        self.project = Path(project)
        self.credentials = credentials
        self.launcher = launcher
        self.transport = transport
        self.restore_waiting = restore_waiting
        self.application = None
        self.catalog = None
        self._context = None
        self._closed = False

    def __enter__(self):
        if self.application is not None or self._closed:
            raise RuntimeError("research service host cannot be reopened")
        try:
            logger.info("共享 Research Runtime 初始化")
            if self.transport is None:
                context = running_service(
                    self.root, credentials=self.credentials,
                    task_admission=TaskConnectionAdmission(TaskRepository(self.root)),
                )
                self.transport = context.__enter__()
                self._context = context
            self.credentials = None
            self.application = build_task_application(
                self.root,
                self.arguments,
                self.transport.account,
                self.project,
                launcher=self.launcher,
            )
            self.application.supervisor.open(restore_waiting=self.restore_waiting)
            account = self.transport.account
            self.catalog = PlatformCatalog(account)
            knowledge = IntelligenceRepository(ProjectLayout.discover().catalog_root(self.root))
            tasks = TaskRepository(self.root)
            verify_feedback = ReviewedFeedbackEvidence(tasks).verify
            hints = CognitionHints(knowledge, knowledge,
                                   feedback=FeedbackHints(knowledge, verify=verify_feedback),
                                   native_feedback=NativeFeedbackHints(knowledge, verify_feedback))
            cognition_evidence = CognitionEvidence(tasks, self.catalog, account.runtime_id,
                                                   account.allocator, hints=hints, knowledge=knowledge)
            self.transport.attach_task_control(TaskControlEndpoint(self.application,
                                                                  cognition_evidence=cognition_evidence))
            logger.info("共享 Research Runtime 已就绪")
            return self
        except BaseException as exc:
            logger.error("Research Runtime 初始化失败 error=%s", failure_detail(exc))
            try:
                self.close()
            except Exception as cleanup:
                exc.add_note("service cleanup failed: " + type(cleanup).__name__)
            raise

    def close(self):
        if self._closed:
            return
        self._closed = True
        failures = []
        if self.application is not None:
            try:
                self.application.supervisor.close()
            except Exception as exc:
                failures.append(exc)
        if self._context is not None:
            try:
                self._context.__exit__(None, None, None)
            except Exception as exc:
                failures.append(exc)
        self.credentials = None
        if failures:
            logger.error("Research Runtime 关闭失败 count=%s", len(failures))
            raise ExceptionGroup("research service resources could not close", failures)
        logger.info("共享 Research Runtime 已关闭")

    def __exit__(self, exc_type, exc, traceback):
        self.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--registry", type=Path)
    args = parser.parse_args()
    configure_logging(log_path=args.state_root.resolve() / "state" / "logs" / "runtime" / f"runtime-{os.getpid()}.log")
    options = ["--state-root", str(args.state_root.resolve())]
    for name in ("config", "registry"):
        if value := getattr(args, name):
            options.extend(["--" + name, str(value.resolve())])
    with ResearchServiceHost(
        root=args.state_root,
        arguments=options,
        project=Path(__file__).resolve().parents[2],
    ):
        try:
            Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
