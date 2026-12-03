"""Configurable role ownership and explicit provider construction.

The application chooses a task; roles choose capabilities; backends implement
model transport. The router itself never invokes a BRAIN tool or simulation.
"""
from threading import Lock

from alpha_research.agents.configuration import RoleRoutingConfig
from alpha_research.agents.model_contracts import ProviderRequest, ProviderResponse
from alpha_research.integrations.model.errors import ModelError


class RoleRouter:
    """Own role resolution, lazy provider instances and their invocation gates."""
    def __init__(self, config, *, backend_factory):
        self.routing = RoleRoutingConfig.parse(config)
        self.backend_factory = backend_factory
        self.instances = {}
        self._instance_locks = {}
        self._factory_lock = Lock()

    def route_for(self, task):
        """One validated snapshot of role, backend identity and provider spec."""
        return self.routing.resolve(task)

    def _backend(self, task):
        binding = self.route_for(task)
        # Lazy construction and lock creation must be one transaction.
        with self._factory_lock:
            if binding.backend_name not in self.instances:
                self.instances[binding.backend_name] = self.backend_factory(binding.backend)
                self._instance_locks[binding.backend_name] = Lock()
            return (binding, self.instances[binding.backend_name],
                    self._instance_locks[binding.backend_name])

    def complete(self, invocation):
        if not isinstance(invocation, ProviderRequest):
            raise ModelError("role routing requires an immutable provider invocation")
        _, backend, call_lock = self._backend(invocation.task)
        with call_lock:
            response = backend.complete(invocation)
        if not isinstance(response, ProviderResponse):
            raise ModelError("provider returned no invocation response")
        return response
