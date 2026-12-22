from collections import Counter

MAX_INPUT_BYTES = 120 * 1024 * 1024

MAX_ROWS_PER_FILE = 2_000_000

MAX_DATES = 366

def _round(value):
    return round(value, 8)

def _observed_equal_value_runs(dates, signal_by_date):
    """Lengths count consecutive export observations, not elapsed market days.

    A missing/non-null gap breaks the run; the same value reappearing after
    that gap does not establish that the signal stayed unchanged.
    """
    lengths = Counter()
    active = {}
    for day in dates:
        current = {}
        for instrument, value in signal_by_date[day].items():
            if value is None:
                continue
            previous = active.get(instrument)
            if previous is None:
                current[instrument] = (value, 1)
            elif previous[0] == value:
                current[instrument] = (value, previous[1] + 1)
            else:
                lengths[previous[1]] += 1
                current[instrument] = (value, 1)
        for instrument, (_, length) in active.items():
            if instrument not in current:
                lengths[length] += 1
        active = current
    for _, length in active.values():
        lengths[length] += 1
    return [
        {"consecutive_exported_observations": length, "run_count": count}
        for length, count in sorted(lengths.items())
    ]
