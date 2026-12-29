"""Named, parameterized PostgreSQL statements. Only these modules define SQL."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Statement:
    text: str
