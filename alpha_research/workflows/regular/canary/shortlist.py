import math

RESEARCH_COVERAGE_SCREEN = 0.50  # research triage heuristic, NOT a BRAIN platform gate

PRIORITY = (
    ("R2_SMOOTH_10", "Isolate revision smoothing and potential turnover impact."),
    ("R2_RELATIVE_20", "Test unusual revisions while investigating zero-variance and sparse-history risk."),
    ("R2_PERSISTENCE_5", "Complex nested windows can compound missingness and turnover."),
)

def _coverage(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return float(value) if 0 <= value <= 1 else None
