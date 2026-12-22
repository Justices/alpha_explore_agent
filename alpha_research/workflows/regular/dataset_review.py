class DatasetReviewError(ValueError):
    pass

FINAL_STATUSES = frozenset({"complete", "no_selection"})
