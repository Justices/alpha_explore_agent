"""Public Workbench record validation and edit conflict."""

from alpha_research.domain.manual_records import validate_workbench_records

__all__ = ["validate_workbench_records", "WorkbenchRecordConflict"]


class WorkbenchRecordConflict(ValueError):
    """The browser snapshot is older than the current project records."""
