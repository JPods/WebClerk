"""The emails a document sends by itself: a quote or an invoice released, an order made, cash complete
or added to a document (add_cash).

A company turns each kind on or off by itself: ``email.automatic.<model>`` in its company profile, for invoice,
order, quote and cash (Bill, Q835; the defaults are setting_pydantic.AutomaticEmail's). ``automatic_email_on``
reads it. It governs these four and nothing else: a password link, an invitation, a letter and a document email
sent from a report (email_documents.py) go because a person asked for them, and always go.

An email that would have gone and did not is kept for the person who caused it, who can send it
with one press (unsent_emails.py): it is cash that is not money received from a customer (Bill,
2026-12-20, Q443), or the mail server failed, or the document waits on a person (on hold, sign-off, a hand lock). One that has ended
by then is not kept. While a company has a kind turned off, none of that
kind is kept or told: nobody expected it (Bill, Q836). It can still be sent from its Email report.

Every document email that is sent, by itself, from an Email report or from the unsent list, goes through
``send``, which adds one line to the document's comments.public: when, the subject and to whom (Bill,
2026-12-29). That line is the one record of it; comments.process has none.

A record loaded from elsewhere (caused_by.an_import) emails nobody. Cash emails only for a person's
own act or a card the gateway charged: never for an agent, a seed or a bank file (Q447).

Each template says only what is true of its record, so the amounts it may speak of are worked out
here: what is due is said when something is due, and a credit is written as a positive amount.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from html import unescape
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from pydantic import ValidationError as PydanticError

from apps.communications.models import Email
from apps.core.models import Contact
from apps.core.models.setting_pydantic import AutomaticEmail, CompanyEmail
from apps.core.services import caused_by
from common import outbound_mail

logger = logging.getLogger(__name__)

NOT_FROM_CUSTOMER = 'not_from_customer'
HELD_STATUS = 'held_status'
MAIL_FAILED = 'mail_failed'


def automatic_email() -> AutomaticEmail:
    """The company profile's ``config.email.automatic``. Read from the database, not the cache: once an
    email is turned off, the next document sends nothing."""
    from apps.core.models import Setting
    config = (Setting.objects.filter(purpose='wc:company_profile', is_active=True)
              .values_list('config', flat=True).first()) or {}
    return checked_email(config.get('email')).automatic


def automatic_email_on(model: str) -> bool:
    """Whether this kind of document emails by itself: the one question every automatic email asks. A
    model with no switch has no automatic email, and asking for one is a fault in the code."""
    if model not in AutomaticEmail.model_fields:
        raise ValueError(f'{model} has no automatic email: config.email.automatic names {", ".join(AutomaticEmail.model_fields)}.')
    return getattr(automatic_email(), model)


def checked_email(block: Any) -> CompanyEmail:
    """What the company profile's ``config.email`` says, or ValueError."""
    if not isinstance(block or {}, dict):
        raise ValueError('The company profile\'s config.email is an object.')
    try:
        return CompanyEmail(**(block or {}))
    except PydanticError as e:
        if any(error['type'] == 'value_error' for error in e.errors()):
            raise ValueError(f"The company profile's config.email: {e.errors()[0]['ctx']['error']}.") from e
        wrong = ', '.join('config.email.' + '.'.join(str(part) for part in error['loc']) for error in e.errors())
        raise ValueError(f'The company profile\'s config.email.automatic holds true or false for each of '
                         f'{", ".join(AutomaticEmail.model_fields)}, and nothing else. Wrong: {wrong}.') from e


def is_agent(person) -> bool:
    return person.role == 'agent' or outbound_mail.is_internal(person.email)


@dataclass(frozen=True)
class Letter:
    """One document's email, ready to be written."""
    template: str
    subject: str
    to: List[str]
    #: The document or cash it is about, whose comments.public says it was sent.
    record: Any
    context: Dict[str, Any] = field(default_factory=dict)
    #: Why it never goes by itself; '' when it does.
    held: str = ''


def log_failed(record, error: Exception) -> None:
    """One line in the server log: which document, whose contact and what kind of failure. Not the error's own words or its
    trace: a mail server's refusal names the address."""
    code = getattr(error, 'smtp_code', None)
    logger.error('[MAIL] %s %s to contact %s: not sent, %s%s', record._meta.model_name, record.pk, record.contact_id,
                 type(error).__name__, f' {code}' if code else '')


def to_whom(contact: Contact, sent_to: List[str]) -> str:
    """Who the line in comments.public says an email went to: the contact's name and the address of theirs it was sent
    to, or the address alone when they have no name (Bill, Q839). ``sent_to`` is the letter's list; an address on it that
    is not the contact's own is left out. An employee who is the contact is named without theirs, for the customer
    reads this line."""
    from apps.core.services.access import STAFF_ROLES
    from apps.core.services.comment_stamp import holds_address
    name = Contact.names_joined(contact.name_first, contact.name_last)
    name = '' if holds_address(name) else name
    if contact.is_staff or contact.is_superuser or contact.role in STAFF_ROLES:
        return name or contact.role or 'staff'
    own = [a for a in dict.fromkeys(TransactionEmailService.contact_addresses(contact.pk))
           if a in sent_to and not outbound_mail.is_internal(a)]
    return ' '.join(filter(None, (name, ', '.join(own)))) or "the customer's contact on file"


class TransactionEmailService:
    """Service for sending email notifications for transaction events."""

    @staticmethod
    def contact_addresses(contact_id: int) -> list[str]:
        """The contact's own addresses: their email, and those of their emails that are verified and
        not opted out. Every person who gets a document's email gets it through these."""
        contact = Contact.objects.filter(id=contact_id).first() if contact_id else None
        if contact is None:
            return []
        emails = [contact.email] if contact.email else []
        # refs.links.email entries may be plain IDs or dicts with an 'id' key
        email_ids = [
            (e['id'] if isinstance(e, dict) else e)
            for e in contact.refs.get('links', {}).get('email', [])
            if (isinstance(e, dict) and 'id' in e) or isinstance(e, (int, str))
        ]
        for email_obj in Email.objects.filter(id__in=email_ids).filter(is_verified=True, opt_out=''):
            emails.append(email_obj.email)
        return emails

    @staticmethod
    def get_recipient_emails(contact_id: int) -> list[str]:
        """Everyone a document's email goes to: the contact's addresses, and the installation's additional recipients.

        The person is the document's contact (contact_id). It was read from customer_id, the
        customer organization's id, so the mail went to whichever person happened to carry
        that number. A document with no contact mails no one."""
        if not Contact.objects.filter(id=contact_id or 0).exists():
            return []
        emails = TransactionEmailService.contact_addresses(contact_id)

        # Add additional recipients from settings
        for email in settings.EMAIL_ADDITIONAL_RECIPIENTS.split(','):
            email = email.strip()
            if email and email not in emails:
                emails.append(email)
        return emails

    @staticmethod
    def when(epoch_ms) -> Optional[datetime]:
        """A record's dt_ stamp (UTC epoch ms) as a date a template can write."""
        return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc) if epoch_ms else None

    @staticmethod
    def subject(what: str, document) -> str:
        """A document has no name: its number and its purpose say which one it is
        (Bill, 2026-12-13: "we can use .purpose instead of name")."""
        told = ' '.join(x for x in (str(document.ida or '').strip(), str(document.purpose or '').strip()) if x)
        return f'{what} - {told}' if told else what

    # ── what each document says ──────────────────────────────────────

    @classmethod
    def letter(cls, record) -> Optional[Letter]:
        """The email this document sends, or None when there is nobody to send it to or
        nothing to say."""
        to = cls.get_recipient_emails(record.contact_id)
        if not to:
            return None
        kind = record._meta.model_name
        made = {'quote': cls._quote, 'order': cls._order, 'invoice': cls._invoice, 'cash': cls._cash}[kind](record)
        if made is None:
            return None
        template, subject, extra, held = made
        return Letter(template, subject, to, record, held=held, context={
            kind: record, 'contact': Contact.objects.get(id=record.contact_id),
            'company_name': settings.COMPANY_NAME, **extra})

    @classmethod
    def _quote(cls, quote):
        return ('quote_released', cls.subject('Your Quote', quote),
                {'when': cls.when(quote.dt_modified), **cls._amounts(quote)}, '')

    @classmethod
    def _order(cls, order):
        return ('order_created', cls.subject('Order Created', order),
                {'when': cls.when(order.dt_created), **cls._amounts(order)}, '')

    @staticmethod
    def _amounts(document) -> Dict[str, Any]:
        """total and due when above zero; credit, positive, when the total is below. None when not."""
        totals = document.totals or {}
        total = Decimal(str(totals.get('total') or 0))
        balance = totals.get('balance')
        due = total if balance is None else Decimal(str(balance))
        return {'total': total if total > 0 else None, 'credit': -total if total < 0 else None,
                'due': due if total > 0 and due > 0 else None}

    @classmethod
    def _invoice(cls, invoice):
        amounts = cls._amounts(invoice)
        if amounts['credit']:       # a negative invoice: we owe them (Bill, 2026-12-20)
            return ('credit_memo', cls.subject('Credit Memo', invoice), {'when': cls.when(invoice.dt_modified), **amounts}, '')
        # The invoice's terms as its ledger reads them (its ida, else the company default).
        # It read invoice.term — a field no invoice had — so every email said "Net 30".
        from apps.accounts.services.terms_ledger import resolve_term
        term = resolve_term(invoice)
        return ('invoice_sent', cls.subject('Invoice Sent', invoice),
                {'when': cls.when(invoice.dt_modified), 'terms': term.description or term.ida, **amounts}, '')

    @classmethod
    def _cash(cls, cash):
        """Only money received from a customer is "Payment received". Other cash has its own
        words, true of it, and goes only when a person presses Send (Bill, 2026-12-20, Q443)."""
        from apps.accounts.services.journalize import customer_of, settles_payable
        from apps.transactions.services.cash.cash_pending import ADJUSTMENT_METHODS
        method = (cash.method or '').strip().lower()
        if not cash.amount:
            return None
        if method in ADJUSTMENT_METHODS:
            what = method.replace('-', ' ')
            # The email never names the kind: "write off" could read as forgiving a debt (Q448).
            return ('cash_adjusted', 'Adjustment to Your Account', {'size': cash.amount},
                    f'This is an adjustment ({what}). No money was received.')
        if cash.is_paid_out:
            refund = bool(customer_of(cash)) and not settles_payable(cash)
            return ('cash_paid_out', 'Refund Sent to You' if refund else 'Payment Sent to You',
                    {'refund': refund, 'size': cash.amount,
                     'memo': bool(cash.invoice_id) and bool(cls._amounts(cash.invoice)['credit'])},
                    'This is a refund: money paid out, not received.' if refund else 'This is money paid out, not received.')
        from_vendor = cash.vendor_id and not customer_of(cash)
        invoice = cash.invoice if cash.invoice_id else None
        amounts = cls._amounts(invoice) if invoice else {}
        settled = amounts.get('total') and not amounts['due']
        adjusted = invoice is not None and Decimal(str((invoice.totals or {}).get('adjusted') or 0))
        return ('cash_received', 'Payment Received - Thank You',
                {'due': amounts.get('due'), 'paid_in_full': bool(settled and not adjusted)},
                'This money came from a vendor, not a customer.' if from_vendor else '')

    # ── sending ──────────────────────────────────────────────────────

    @classmethod
    def after_commit(cls, record) -> None:
        """Email about this record once its save is committed, read fresh, for what is done to it in
        the same command (cash is applied) is in the email too."""
        if caused_by.importing():
            return

        def work():
            saved = type(record).objects.filter(pk=record.pk).first()
            if saved is not None:
                cls.notify(saved)
        transaction.on_commit(work)

    @staticmethod
    def _cash_is_news(cash) -> bool:
        """A person did it, or the gateway charged a card (its answer may come with nobody signed in)."""
        if cash.gateway_transaction_id and cash.gateway != 'manual':
            return True
        person = Contact.objects.filter(pk=caused_by.person_id() or 0).first()
        return person is not None and not is_agent(person)

    @staticmethod
    def send(letter: Letter) -> outbound_mail.Outcome:
        """Write the email and hand it to the one way out. On demo data it goes to the person who
        caused it and to no one else; that is outbound_mail.send's. A failure raises. One that was sent is
        written on its document."""
        html = render_to_string(f'transactions/emails/{letter.template}.html', letter.context)
        # The plain text version: what the body says, without the style sheet
        words = unescape(strip_tags(re.sub(r'(?is)<head>.*?</head>', '', html)))
        text = '\n'.join(line for line in (x.strip() for x in words.splitlines()) if line)
        admin = settings.EMAIL_ADMIN_RECIPIENT if settings.EMAIL_BCC_ADMIN else ''
        outcome = outbound_mail.send(subject=letter.subject, text=text, html=html, to=letter.to,
                                     bcc=[admin] if admin and admin not in letter.to else [])
        if outcome.sent:
            TransactionEmailService._say_sent(letter)
        return outcome

    @staticmethod
    def _say_sent(letter: Letter) -> None:
        """One line in the document's comments.public, stamped with who and when. Written without a save, as a
        command's note is: a posted document takes it, and an open form stays current; the save door keeps the line when
        such a form saves its comments (hold_emailed). The email has gone, so a line that cannot be written is logged,
        without the error's own words, and never reported as an email that failed."""
        from apps.core.services.comment_stamp import EMAIL, append_comment, without_addresses
        Model, pk = type(letter.record), letter.record.pk
        whom = (to_whom(letter.context['contact'], letter.to) if outbound_mail.mode() == outbound_mail.REAL
                else "the sender's own demo address, not the customer")
        try:
            with transaction.atomic():
                document = Model.objects.select_for_update(of=('self',)).filter(pk=pk).first()
                if document is None:            # deleted since: nothing is left to write on
                    return
                append_comment(document, 'public', f'Emailed: {without_addresses(letter.subject)}, to {whom}', user=caused_by.person_id(),
                               source=EMAIL, data={'dt': int(time.time() * 1000)})
                Model.objects.filter(pk=pk).update(comments=document.comments)
        except Exception as e:  # noqa: BLE001 — see above
            logger.error('%s %s was emailed, and its comments.public does not say so: %s', Model._meta.model_name, pk,
                         type(e).__name__)

    @classmethod
    def notify(cls, record) -> bool:
        """After the save is committed: send this document's email, or keep it for the person who
        caused it and tell them why; do neither while the company has this kind off. Nothing here may fail the save, which has already succeeded."""
        from apps.transactions.services import unsent_emails
        from apps.transactions.services.email_documents import held
        from apps.transactions.services.validate_status import ENDED, word
        try:
            if record._meta.model_name == 'cash' and not cls._cash_is_news(record):
                return False
            if not automatic_email_on(record._meta.model_name):
                return False
            letter = cls.letter(record)
            if letter is None or word(record.status) in ENDED:
                return False
            waits = held(record)
            why, detail = ((HELD_STATUS, f'It was not emailed: {waits}.') if waits else
                           (NOT_FROM_CUSTOMER, letter.held) if letter.held else ('', ''))
            if not why:
                outcome = cls.send(letter)
                if outcome.why != 'not_sent':       # gone, or the person was told why (demo data)
                    return outcome.sent
                why, detail = MAIL_FAILED, outcome.message
        except Exception as e:  # noqa: BLE001 — the document is saved; the person is told the email failed
            log_failed(record, e)
            why, detail = MAIL_FAILED, 'The email could not be sent. The server log has the reason.'
        unsent_emails.keep(record, why, detail)
        return False
