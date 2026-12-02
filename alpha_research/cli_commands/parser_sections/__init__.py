"""Domain-grouped command-line parser registrations."""
from .diagnostics import register_diagnostics_commands
from .models import register_model_commands
from .orchestration import register_orchestration_commands
from .research import register_research_commands
from .knowledge import register_knowledge_commands
from .canary import register_canary_commands
from .maintenance import register_maintenance_commands

__all__ = [
    "register_diagnostics_commands",
    "register_model_commands",
    "register_orchestration_commands",
    "register_research_commands",
    "register_knowledge_commands",
    "register_canary_commands",
    "register_maintenance_commands",
]
