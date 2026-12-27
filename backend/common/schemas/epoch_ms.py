"""A stored dt_: UTC epoch ms, a whole number (Bill, 2026-12-26). Never text, and never seconds, which would
read as January 1970."""
from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator

#: March 1973 in ms; as seconds, the year 5138. A smaller number is seconds, or no date at all.
SMALLEST = 100_000_000_000
COACHING = ('is not a UTC time in epoch milliseconds, such as 1830006020000. For a day with no time, send '
            '23:59 local time on that day')


def is_epoch_ms(value: Any) -> bool:
    """True for a stored time, and for 0, which says none is set."""
    return type(value) is int and (value == 0 or value >= SMALLEST)


def _check(value: Any) -> int:
    if not is_epoch_ms(value):
        raise ValueError(f'{value!r:.60} {COACHING}')
    return value


EpochMs = Annotated[int, BeforeValidator(_check)]
