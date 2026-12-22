from alpha_research.errors import ResearchControlError

_SIMULATION = frozenset(("simulate_batch", "simulate_super", "simulate_canary_once"))

_MUTATIONS = frozenset(("tag_alpha", "sync_backtest_cache", "submit_alpha",
                        "set_alpha_properties"))

_READ_SETUP = frozenset(("validate_simulation_settings",))

class BoundedSimulationGateway:
    """One owner, exact write budget; stop before the next non-idempotent call.

    The domain's normal Gateway keeps its existing command and RA-gate policy.
    This wrapper does not perform a POST retry; a transport exception consumes
    the slot and leaves the ControlTaskService execution budget reserved.
    """

    def __init__(self, original, *, max_simulation_requests):
        if (type(max_simulation_requests) is not int
                or not 1 <= max_simulation_requests <= 16):
            raise ResearchControlError("external grant Simulation limit is invalid")
        self._original = original
        self.limit = max_simulation_requests
        self.attempted = 0

    @property
    def alpha_lookup(self):
        return self._original.alpha_lookup

    @alpha_lookup.setter
    def alpha_lookup(self, value):
        self._original.alpha_lookup = value

    def call(self, command, **params):
        if command in _MUTATIONS:
            raise ResearchControlError("live pilot forbids Alpha/tag mutation and submission")
        if command in _SIMULATION:
            if self.attempted >= self.limit:
                raise ResearchControlError("single-Task Simulation authorization exhausted")
            # Increment *before* handing control to the platform. Failure,
            # timeout or lost ACK must not make this operation retryable.
            self.attempted += 1
        return self._original.call(command, **params)
