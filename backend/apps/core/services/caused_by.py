"""The signed-in person behind what is running now, for as long as it runs.

An email made on demo data goes to the person who caused it (common/outbound_mail.py), and it is
made far from the request: in a signal, after the commit, in a worker. So the person is kept here:

  - a web request: whoever is signed in on it (ActorMiddleware). Read when asked, never before:
    token logins are known only once the view has authenticated them.
  - a background task: whoever started it. Their id travels in the task's headers, so no task
    takes it as an argument, and a task that starts another passes it on. A task the clock
    started has nobody.
  - a door verb run by our own code as a person: the door's acting actor.

What the person must be told on screen is collected here too, and leaves as a response header.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, Optional

from celery.signals import before_task_publish, task_postrun, task_prerun

#: The task header that carries the person's id.
TASK_HEADER = 'wc_caused_by'

_ASK: contextvars.ContextVar[Optional[Callable[[], Optional[int]]]] = contextvars.ContextVar(
    'wc_caused_by', default=None)
_TOLD: contextvars.ContextVar[Optional[Dict[str, str]]] = contextvars.ContextVar('wc_told', default=None)


def person_id() -> Optional[int]:
    """The Contact id of the signed-in person behind this, or None."""
    from apps.core.services.door import acting_actor
    actor = acting_actor()
    if actor is not None and actor.user_id:
        return actor.user_id
    ask = _ASK.get()
    return ask() if ask else None


@contextmanager
def request_person(request: Any) -> Iterator[Dict[str, str]]:
    """While a request is answered. Yields what is to be told: {code: message}."""
    def signed_in() -> Optional[int]:
        user = getattr(request, 'user', None)
        return user.pk if user is not None and user.is_authenticated else None
    told: Dict[str, str] = {}
    asking, telling = _ASK.set(signed_in), _TOLD.set(told)
    try:
        yield told
    finally:
        _ASK.reset(asking)
        _TOLD.reset(telling)


def tell(code: str, message: str) -> None:
    """Say this on the person's screen, once for each code. With no screen there is no one to tell."""
    told = _TOLD.get()
    if told is not None:
        told[code] = message


_IMPORTING: contextvars.ContextVar[bool] = contextvars.ContextVar('wc_importing', default=False)


@contextmanager
def an_import() -> Iterator[None]:
    """While records made elsewhere are loaded. They are history, not something that happened now,
    so no document emails anyone about them."""
    token = _IMPORTING.set(True)
    try:
        yield
    finally:
        _IMPORTING.reset(token)


def importing() -> bool:
    return _IMPORTING.get()


# ── background tasks ─────────────────────────────────────────────────

@before_task_publish.connect(weak=False, dispatch_uid='wc-caused-by-publish')
def _send_along(headers=None, **_kw) -> None:
    person = person_id()
    if headers is not None and person:
        headers[TASK_HEADER] = person


@task_prerun.connect(weak=False, dispatch_uid='wc-caused-by-prerun')
def _take_up(task=None, **_kw) -> None:
    if task is None or task.request.is_eager:      # run inline: still the caller's person
        return
    person = task.request.get(TASK_HEADER) or (task.request.headers or {}).get(TASK_HEADER)
    _ASK.set((lambda: int(person)) if person else None)


@task_postrun.connect(weak=False, dispatch_uid='wc-caused-by-postrun')
def _put_down(task=None, **_kw) -> None:
    if task is not None and not task.request.is_eager:
        _ASK.set(None)
