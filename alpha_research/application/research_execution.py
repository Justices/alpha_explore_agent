"""Adapt admitted research outcomes and model-free maintenance to the CLI."""

import json

from alpha_research.application.controlled_execution import ControlledResearchExecution
from alpha_research.domain.outcomes import Disposition
from alpha_research.application.planning import ResearchPlanner
from alpha_research.observability import get_logger

logger = get_logger(__name__)


_EXIT_CODES = {
    Disposition.COMPLETED: 0,
    Disposition.PARTIAL: 2,
    Disposition.STOPPED: 130,
    Disposition.BLOCKED: 2,
    Disposition.UNRESOLVED: 3,
    Disposition.FAILED: 1,
}


class ResearchCommandExecutor:
    """Map domain completion to CLI output after the Agent has drained its work."""

    def execute(self, args, resources):
        if resources.agent is not None:
            recovery = resources.research.recovery
            outcome = (
                resources.agent.resume(recovery) if recovery else resources.agent.run()
            )
            structured = outcome.to_record()
            structured.pop("result")
            result = outcome.result
            result.setdefault("status", outcome.disposition.value)
            print(
                json.dumps(
                    {
                        **result,
                        "workflow_outcome": structured,
                        "execution_session_ref": str(resources.agent.session_ref),
                    },
                    ensure_ascii=False,
                )
            )
            logger.info("工作流结果已生成 disposition=%s", outcome.disposition.value)
            return _EXIT_CODES[outcome.disposition]
        if args.command == "sync-backtest-cache":
            result = resources.gateway.call("sync_backtest_cache")
        elif args.command == "tag-alpha":
            result = resources.gateway.call(
                "tag_alpha",
                alpha_id=args.alpha_id,
                apply=args.apply,
                diagnostic=args.diagnostic,
            )
        elif args.command == "orchestration-local-pilot-regular":
            from alpha_research.application.control.pilot import (
                run_local_regular_pilot,
            )

            runtime = ControlledResearchExecution(resources)
            control_root = (
                resources.identity[0] if resources.identity else resources.root
            )
            result = run_local_regular_pilot(
                control_root,
                runtime,
                args.task_id,
                model_config=resources.config["model"],
                governance_policy=resources.config["model_governance"],
            )
            print(json.dumps(result, ensure_ascii=False))
            disposition = (result.get("result") or {}).get("workflow_outcome", {}).get("disposition")
            return 0 if result.get("status") == "COMPLETED" and disposition == "Completed" else 2
        elif args.command in {"plan-regular", "plan-super", "plan-optimization"}:
            result = ResearchPlanner(resources.root, resources.config, resources.gateway).plan(args.command, args)
        else:
            raise ValueError("research command has no admitted execution")
        print(json.dumps(result, ensure_ascii=False))
        return 0
