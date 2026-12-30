"""Conservative integer tariff for local authority reservations."""
from alpha_research.errors import ResearchControlError


def ceil_cost_usd_micros(*, input_tokens, output_tokens,
                         input_rate_micros_per_million,
                         output_rate_micros_per_million):
    """Single conservative, integer-only tariff computation for research.

    This is a reservation/report estimate, never verified provider billing.
    Do not use floating-point USD or round-to-nearest for hard spending.
    """
    values = (input_tokens, output_tokens,
              input_rate_micros_per_million, output_rate_micros_per_million)
    if any(type(value) is not int or value < 0 for value in values):
        raise ResearchControlError("research model token or tariff invalid")
    numerator = (input_tokens * input_rate_micros_per_million
                 + output_tokens * output_rate_micros_per_million)
    return (numerator + 999_999) // 1_000_000
