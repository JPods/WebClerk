"""The keys this process has opened, so that none is written out by accident.

connection_keys registers each value it opens or encrypts. What leaves by a side way, a log line or an error
report, passes through ``remove`` first (Formatter below; common/error_reports.py). It is the second guard:
code that holds a key still never logs it. Kept in this process's memory only.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import quote, quote_plus

REMOVED = '[key removed]'
#: Shorter than this, a value may be part of an ordinary word: it is removed only where it stands alone.
ANYWHERE = 6

_known: dict = {}


def register(value: str) -> str:
    if value and value not in _known:
        forms = {value, quote(value, safe=''), quote(value), quote_plus(value)}
        whole = '|'.join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
        _known[value] = re.compile(whole if len(value) >= ANYWHERE else rf'(?<![A-Za-z0-9])(?:{whole})(?![A-Za-z0-9])')
    return value


def remove(text: str) -> str:
    for value in sorted(list(_known), key=len, reverse=True):      # a key that holds another goes first
        text = _known[value].sub(REMOVED, text)
    return text


class Formatter(logging.Formatter):
    """Every line of the log, its traceback included."""

    def format(self, record):
        return remove(super().format(record))
