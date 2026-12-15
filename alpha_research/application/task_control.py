"""Authenticated local admission operations; no platform or model invocation."""

from types import SimpleNamespace


class TaskControlEndpoint:
    def __init__(self, application, *, cognition_evidence=None):
        self.application = application
        self.cognition_evidence = cognition_evidence

    def handle(self, request):
        if not isinstance(request, dict):
            raise ValueError("task control requires an object")
        operation = request.get("operation")
        app = self.application
        if operation == "adopt" and set(request) == {
            "operation",
            "operation_id",
            "workflow",
            "target",
            "models",
            "slots",
            "configuration",
            "arguments",
        }:
            return app.adopt(
                request["target"],
                request["workflow"],
                request["models"],
                request["slots"],
                operation_id=request["operation_id"],
                attached=True,
                configuration_snapshot=request["configuration"],
                arguments=self._arguments(request["arguments"]),
            )
        if operation == "enqueue" and set(request) == {
            "operation",
            "operation_id",
            "workflow",
            "command",
            "models",
            "slots",
            "configuration",
        }:
            return app.start(
                request["workflow"],
                request["command"],
                request["models"],
                request["slots"],
                operation_id=request["operation_id"],
                attached=True,
                configuration_snapshot=request["configuration"],
            )
        if operation == "cognition-evidence" and set(request) == {"operation", "task_id", "launch_id"}:
            if self.cognition_evidence is None:
                raise ValueError("cognition evidence service unavailable")
            return self.cognition_evidence.freeze(task_id=request["task_id"], launch_id=request["launch_id"])
        if operation == "status" and set(request) == {"operation", "task_id"}:
            return app.supervisor.tasks.load(request["task_id"])
        if operation == "stop" and set(request) == {"operation", "task_id"}:
            return app.stop(request["task_id"])
        if operation == "resume" and set(request) == {
            "operation",
            "task_id",
            "arguments",
        }:
            return app.supervisor.resume_cli(
                request["task_id"], self._arguments(request["arguments"]), attached=True
            )
        raise ValueError("unsupported task control operation")

    @staticmethod
    def _arguments(args):
        if not isinstance(args, dict) or set(args) - {
            "command",
            "command_arguments",
            "resume_campaign",
            "continuous",
            "workflow",
            "target",
            "batch_dir",
            "intent_path",
            "task_id",
        }:
            raise ValueError("invalid recovery arguments")
        return SimpleNamespace(**args)
