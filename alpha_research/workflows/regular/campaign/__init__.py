"""Regular scheduling rules. The dispatcher persists campaign positions in PostgreSQL."""
from alpha_research.workflows.regular.campaign.contracts import campaign_can_resume

__all__ = ["campaign_can_resume"]
