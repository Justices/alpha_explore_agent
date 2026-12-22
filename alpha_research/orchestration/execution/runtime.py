from alpha_research.simulation.ports import CaseBinding

import re

from alpha_research.orchestration.execution.mock import DomainMockGateway

from alpha_research.errors import ResearchControlError

from alpha_research.integrations.brain.catalog_contract import (
    research_catalog_request_allowed,
)

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_FINAL = "MODEL_MOCK_COMPLETED"

_TASK_MODEL_ACTION = {"super": "construct_super", "optimization": "optimize_alpha"}

_MAX_ATTEMPT_JOURNAL_BYTES = 65_536

class _ScopedScriptedCatalog:
    """Client boundary: exact wire validation before an in-process fake call."""

    def __init__(self, gateway, task, scope):
        if type(gateway) is not DomainMockGateway:
            raise ResearchControlError(
                "offline research catalog refuses real Gateway/driver transports"
            )
        self._gateway = gateway
        self._scope = scope
        self._source_alpha = (
            task["request"].get("alpha_id")
            if task["workflow"] == "optimization"
            else None
        )
        self._task_id = task["task_id"]
        self.calls = []
        self.case_binding = None

    def call(self, command, **params):
        binding = CaseBinding.from_params(params)
        if binding is not None:
            if (
                any(
                    _HEX32.fullmatch(value) is None
                    for value in binding.parameters.values()
                )
                or self.case_binding is not None
                and binding != self.case_binding
            ):
                raise ResearchControlError(
                    "offline case identity differs from its execution binding"
                )
            self.case_binding = binding
        params = {
            key: value
            for key, value in params.items()
            if key not in {"case_key", "run_id"}
        }
        wire = dict(params)
        if command in {
            "get_operators",
            "get_datasets",
            "get_datafields",
            "readonly_probe_datasets",
        }:
            wire = {**self._scope, **wire}
        if not research_catalog_request_allowed(
            command, wire, self._scope, source_alpha_id=self._source_alpha
        ):
            raise ResearchControlError(
                "offline research Catalog action or pinned scope not admitted"
            )
        # Exercise the independently exposed driver-frame entrypoint, not a
        # second copy of the client predicate. A driver rejection MUST stop
        # before any scripted transport operation.
        from alpha_research.integrations.brain.catalog_contract import (
            research_catalog_frame_allowed,
        )

        if not research_catalog_frame_allowed(
            {"cmd": command, **wire}, self._scope, source_alpha_id=self._source_alpha
        ):
            raise ResearchControlError("scripted driver rejected research Catalog read")
        result = self._gateway.call(command, **params)
        self.calls.append(command)
        return result
