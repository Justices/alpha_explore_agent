from alpha_research.integrations.brain.runtime.qualification_jobs import (
    QUALIFICATION_JOB_COMMANDS,
)

from alpha_research.observability import get_logger

logger = get_logger(__name__)

_LOG_COMMANDS = frozenset({
    "simulation_slots", "research_memory_identity", "collect_simulation_job", "readonly_probe_datasets",
    "get_pinned_field_evidence", "research_knowledge_identity",
    "check_simulation_cache", "sync_backtest_cache", "tag_alpha",
    "validate_simulation_settings", "get_datasets", "get_datafields", "get_operators",
    "get_platform_setting_options", "get_simulation_settings_schema", "get_dataset_details",
    "simulate_batch", "enqueue_regular_batch", "enqueue_simulation_resume",
    "simulate_canary_once", "simulate_super", "resume_simulation_batch",
    "check_local_self_correlation", "check_correlation", "audit_alphas",
    "get_user_alphas", "get_alpha_details", "get_alpha_pnl", "get_alpha_yearly_stats",
}) | QUALIFICATION_JOB_COMMANDS
