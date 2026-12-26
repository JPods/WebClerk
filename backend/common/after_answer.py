"""Work a visitor must not wait for, and must not be able to time: ``after_answer(work)``.

Sign-up answers every address the same (2026-12-25, review of fix/w8). Looking the address up,
making the records and talking to the mail server take a different time for a known address than
for a new one, so none of it happens before the answer: the request hands the work here and
answers at once. The work runs in a thread of this process; what it raises is logged, since
nobody is waiting for it. If the process is stopped first the work is lost: the visitor asks again.

Under the test suite the work runs in place: a test's records live in its own open transaction,
which another thread's connection cannot see.
"""
import logging
import threading

logger = logging.getLogger(__name__)


def _run(work) -> None:
    from django.db import connections
    try:
        work()
    except Exception:
        logger.exception('[AFTER_ANSWER] the work failed; nobody was told')
    finally:
        connections.close_all()


def in_a_thread(work) -> threading.Thread:
    thread = threading.Thread(target=_run, args=(work,), name='after-answer', daemon=True)
    thread.start()
    return thread


def after_answer(work) -> None:
    from django.conf import settings
    if settings.TESTING:
        work()
        return
    in_a_thread(work)
