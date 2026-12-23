"""Public metric and identity sort keys backed by assessment_history."""

SORT_FIELDS = {
    "candidate": {"updated_at", "alpha_id", "workflow", "status", "ra_fail_count",
                  "sharpe", "fitness", "turnover", "drawdown", "prod", "self", "pairwise"},
    "preferred": {"updated_at", "alpha_id", "workflow", "status", "sharpe", "fitness",
                  "turnover", "weight"},
}
