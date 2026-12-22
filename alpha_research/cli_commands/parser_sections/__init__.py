"""Domain-grouped command-line parser registrations."""
from .models import register_model_commands
from .research import register_research_commands
from .maintenance import register_maintenance_commands

__all__ = [
    "register_model_commands",
    "register_research_commands",
    "register_maintenance_commands",
]
