"""The one place an email leaves WebClerk from: ``send``.

On demo data no email reaches anyone but the tester. "Demo" here is demo, training and dev: every
kind of data that is not live (Q444). Bill, 2026-12-20: "In the demo data we should only send to
the user stated email. If the user does not provide one, inform them that email will not be sent
from the demo until that address is filled."

    live data                        the real recipients
    demo data, a signed-in person    only the demo address that person filled in (prefs.demo_email);
                                     the email says who would have received it
    ... who has filled in none       nothing is sent, and they are told so on screen
    demo data, nobody signed in      nothing is sent
    the server and the database      nothing is sent, and the reason is said
    disagree on what the data is

Whether it is demo data is core/services/data_set.py's answer; who caused the email is
core/services/caused_by.py's. The mail server's login is checked to be this database's own by
the Connection (mail_backend.py), which refuses a message that did not come through here.
tests/test_outbound_mail.py fails when another module sends by itself.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

from django.utils.html import escape

logger = logging.getLogger(__name__)

REAL, DEMO, STOPPED = 'real', 'demo', 'stopped'

INTERNAL_SUFFIX = '.internal'
#: Set on a message by ``send``; the backend refuses one without it.
PASSED = 'wc_passed_outbound_mail'

#: {kind}: demo, training or dev.
NO_DEMO_ADDRESS = ('This is {kind} data. Email will not be sent from it until you fill in the '
                   'address that all its email should go to.')
NOBODY_SIGNED_IN = ('This is {kind} data. Email from it goes only to the demo address of the person '
                    'signed in, and nobody signed in caused this one, so it was not sent.')


@dataclass(frozen=True)
class Destination:
    """Where email caused by one person goes now. ``why`` is set when it goes nowhere."""
    mode: str
    address: str = ''
    why: str = ''
    message: str = ''


@dataclass(frozen=True)
class Outcome:
    sent: bool
    why: str = ''
    message: str = ''
    to: Tuple[str, ...] = ()


def is_internal(address: str) -> bool:
    """An agent's login address (<name>@<instance-uuid>.internal): never mailed."""
    return (address or '').strip().rstrip('>').lower().endswith(INTERNAL_SUFFIX)


def clean_demo_address(value) -> str:
    """One ordinary email address, or '' for none. ValueError says what is wrong."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    address = str(value or '').strip()
    if not address:
        return ''
    try:
        validate_email(address)
    except ValidationError:
        raise ValueError('The demo email address must be one email address, such as name@company.com.')
    if is_internal(address):
        raise ValueError('An address ending in .internal receives no email. Give one you can read.')
    return address


def mode() -> str:
    from apps.core.services import data_set
    if not data_set.sources_agree():
        return STOPPED
    return DEMO if data_set.is_disposable() else REAL


def demo_address(person_id: int) -> str:
    """The address this person filled in for themselves, read from the database."""
    from apps.core.models import Contact
    prefs = Contact.objects.filter(pk=person_id).values_list('prefs', flat=True).first()
    try:
        return clean_demo_address((prefs or {}).get('demo_email'))
    except ValueError:              # written around the door; they are asked to fill it in
        return ''


def destination(person_id: Optional[int]) -> Destination:
    from apps.core.services import data_set
    now = mode()
    if now == REAL:
        return Destination(REAL)
    if now == STOPPED:
        return Destination(STOPPED, why='data_set_unclear', message=(
            f'Email is not sent: it is not certain whether this is demo data. {data_set.disagreement()}'))
    kind = data_set.data_set_kind()
    if not person_id:
        return Destination(DEMO, why='nobody_signed_in', message=NOBODY_SIGNED_IN.format(kind=kind))
    address = demo_address(person_id)
    if not address:
        return Destination(DEMO, why='no_demo_address', message=NO_DEMO_ADDRESS.format(kind=kind))
    return Destination(DEMO, address=address)


def destination_now() -> Destination:
    """For the person behind what is running now. They are told on screen when it is nowhere."""
    from apps.core.services import caused_by
    person = caused_by.person_id()
    where = destination(person)
    if where.why and person:
        caused_by.tell(where.why, where.message)
    return where


def send(*, subject: str, text: str, to: Iterable[str], cc: Iterable[str] = (), bcc: Iterable[str] = (),
         html: str = '', account_id: Optional[int] = None) -> Outcome:
    """Send one email, or say why it was not sent. A mail server that refuses it raises.

    ``account_id``: the email is a person's own account mail (a password link asked for before
    signing in). On demo data it goes to that account's demo address, and nobody is told on
    screen, since that would tell a stranger who has an account."""
    from django.conf import settings
    from django.core.mail import EmailMultiAlternatives
    to, cc, bcc = _outside(to, subject), _outside(cc, subject), _outside(bcc, subject)
    if not (to or cc or bcc):
        return Outcome(False, 'no_recipient', 'There is no address to send this to.')
    where = destination(account_id) if account_id else destination_now()
    if where.why:
        logger.warning('[MAIL] not sent (%s): %s', where.why, subject)
        return Outcome(False, where.why, where.message)
    if where.mode == DEMO:
        subject, text, html = _say_who(subject, text, html, to, cc, bcc)
        to, cc, bcc = [where.address], [], []
    message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, to, bcc, cc=cc)
    if html:
        message.attach_alternative(html, 'text/html')
    setattr(message, PASSED, True)
    if not message.send():
        return Outcome(False, 'not_sent', 'The mail server took no message.')
    return Outcome(True, to=tuple(to + cc + bcc))


def _outside(addresses: Iterable[str], subject: str) -> List[str]:
    """Without the agents' own addresses, so mail meant for them never leaves this instance."""
    if isinstance(addresses, str):
        raise TypeError('to, cc and bcc are lists of addresses')
    addresses = [a for a in addresses if a]
    kept = [a for a in addresses if not is_internal(a)]
    if len(kept) < len(addresses):
        logger.info('[MAIL] %d agent address(es) left out: %s', len(addresses) - len(kept), subject)
    return kept


def _say_who(subject, text, html, to, cc, bcc):
    from apps.core.services import data_set
    kind = data_set.data_set_kind().title()
    meant = '; '.join(f'{how} {", ".join(people)}' for how, people in
                      (('to', to), ('cc', cc), ('bcc', bcc)) if people)
    line = f'{kind} email. On live data this would have gone {meant}. It was sent only to you.'
    if html:
        shown = f'<p><strong>{escape(line)}</strong></p>'
        html, put = re.subn(r'<body[^>]*>', lambda m: m.group(0) + shown, html, count=1, flags=re.I)
        if not put:
            html = shown + html
    return f'[{kind}] {subject}', f'{line}\n\n{text}', html
