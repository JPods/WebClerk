"""How busy the server is: requests counted per minute, for work that waits for a quiet time.

Bill, 2026-11-28: Alice keeps a stack of changed records and cleans up "in times of low load". There
was no load signal: the request log writes a line per request and counts nothing, and CPU on a
shared desktop says nothing about the web. So the request middleware counts each request in Redis,
one key per UTC minute (<settings.REDIS_NAME>:req:<minute>, kept 10 minutes), and a task asks how many came in the
last few minutes.

Redis, not the Django cache: the cache is per process here (locmem unless CACHE_URL is set), and
the web server and the celery worker must read one counter. The broker's Redis is shared by every
process that runs celery, and nothing that waits for low load runs without celery. If Redis cannot
be reached the count is unknown, and unknown is not low.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

logger = logging.getLogger(__name__)

#: Low load: fewer than LOW_LOAD_REQUESTS requests in the last LOW_LOAD_MINUTES minutes (the lead,
#: 2026-11-28, Bill to confirm from what the counter shows).
LOW_LOAD_REQUESTS = 30
LOW_LOAD_MINUTES = 5
KEEP_S = 600

_client = None


def _redis():
    global _client
    if _client is None:
        import redis
        from django.conf import settings
        _client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_timeout=0.2,
                                       socket_connect_timeout=0.2)
    return _client


def _key(minute: int) -> str:
    """This database's own counter: a copy on the same Redis keeps another."""
    from django.conf import settings
    return f'{settings.REDIS_NAME}:req:{minute}'


def _minute(now: Optional[float] = None) -> int:
    return int((now if now is not None else time.time()) // 60)


def count_request(now: Optional[float] = None) -> None:
    """One request, counted in this minute. Never fails a request."""
    try:
        key = _key(_minute(now))
        pipe = _redis().pipeline()
        pipe.incr(key)
        pipe.expire(key, KEEP_S)
        pipe.execute()
    except Exception:  # noqa: BLE001 — a request is never refused for its own count
        pass


def recent_requests(minutes: int = LOW_LOAD_MINUTES, now: Optional[float] = None) -> Optional[int]:
    """Requests in the last `minutes` minutes, this one included; None when Redis is not reachable."""
    try:
        last = _minute(now)
        values = _redis().mget([_key(m) for m in range(last - minutes + 1, last + 1)])
    except Exception as exc:  # noqa: BLE001
        logger.warning('load: request counter not reachable: %s', exc)
        return None
    return sum(int(v) for v in values if v is not None)


def is_low(now: Optional[float] = None) -> tuple[bool, str]:
    """(low, why): why is what a skipped run says in its Log row."""
    count = recent_requests(now=now)
    if count is None:
        return False, 'request counter not reachable: load unknown'
    if count >= LOW_LOAD_REQUESTS:
        return False, f'{count} requests in the last {LOW_LOAD_MINUTES} minutes (low is under {LOW_LOAD_REQUESTS})'
    return True, f'{count} requests in the last {LOW_LOAD_MINUTES} minutes'
