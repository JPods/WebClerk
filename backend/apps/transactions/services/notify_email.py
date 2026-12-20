from django.template.loader import render_to_string
from django.conf import settings
from django.utils.html import strip_tags
import re
from datetime import datetime, timezone
from html import unescape
from typing import Optional, Dict, Any
import logging

from common import outbound_mail

logger = logging.getLogger(__name__)
from apps.communications.models import Email
from apps.core.models import Contact
from apps.transactions.models import Quote, Order, Invoice, Cash


class TransactionEmailService:
    """Service for sending email notifications for transaction events."""

    @staticmethod
    def get_contact_email(contact_id: int) -> Optional[str]:
        """Get the primary email address for a contact."""
        try:
            contact = Contact.objects.get(id=contact_id)
            return contact.email
        except Contact.DoesNotExist:
            return None

    @staticmethod
    def get_recipient_emails(contact_id: int) -> list[str]:
        """Get all valid email addresses for a contact (primary + additional verified emails).

        The person is the document's contact (contact_id). It was read from customer_id, the
        customer organization's id, so the mail went to whichever person happened to carry
        that number. A document with no contact mails no one."""
        emails = []
        if not contact_id:
            return emails
        try:
            contact = Contact.objects.get(id=contact_id)
            # Primary email
            if contact.email:
                emails.append(contact.email)

            # Additional emails that are verified and not opted out
            # refs.links.email entries may be plain IDs or dicts with an 'id' key
            raw_email_refs = contact.refs.get('links', {}).get('email', [])
            email_ids = [
                (e['id'] if isinstance(e, dict) else e)
                for e in raw_email_refs
                if (isinstance(e, dict) and 'id' in e) or isinstance(e, (int, str))
            ]
            for email_obj in Email.objects.filter(id__in=email_ids).filter(is_verified=True, opt_out=''):
                emails.append(email_obj.email)

        except Contact.DoesNotExist:
            pass

        # Add additional recipients from settings
        additional_recipients = getattr(settings, 'EMAIL_ADDITIONAL_RECIPIENTS', '')
        if additional_recipients:
            for email in additional_recipients.split(','):
                email = email.strip()
                if email and email not in emails:
                    emails.append(email)

        return emails

    @staticmethod
    def send_transaction_email(
        template_name: str,
        subject: str,
        recipient_emails: list[str],
        context: Dict[str, Any],
    ) -> bool:
        """Send an HTML email using a template. On demo data it goes to the person who caused it
        and to no one else; that and who is told is outbound_mail.send's. It is tried once: one
        that is not sent is not kept, so nothing sends it later."""
        if not recipient_emails:
            return False

        try:
            # Render HTML content
            html_content = render_to_string(f'transactions/emails/{template_name}.html', context)

            # The plain text version: what the body says, without the style sheet
            words = unescape(strip_tags(re.sub(r'(?is)<head>.*?</head>', '', html_content)))
            text_content = '\n'.join(line for line in (x.strip() for x in words.splitlines()) if line)

            bcc_emails = []

            # Add BCC admin if configured
            if getattr(settings, 'EMAIL_BCC_ADMIN', False):
                admin_email = getattr(settings, 'EMAIL_ADMIN_RECIPIENT', '')
                if admin_email and admin_email not in recipient_emails:
                    bcc_emails.append(admin_email)

            return outbound_mail.send(subject=subject, text=text_content, html=html_content,
                                      to=recipient_emails, bcc=bcc_emails).sent
        except Exception as e:
            logger.error("Failed to send email %s: %s", template_name, e)
            return False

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

    @classmethod
    def send_quote_submitted_notification(cls, quote: Quote) -> bool:
        """Send notification when a quote is submitted."""
        if not getattr(settings, 'EMAIL_NOTIFICATIONS_ENABLED', True):
            return False
        if not getattr(settings, 'EMAIL_QUOTE_SUBMITTED_ENABLED', True):
            return False

        recipient_emails = cls.get_recipient_emails(quote.contact_id)
        if not recipient_emails:
            return False

        context = {
            'quote': quote,
            'when': cls.when(quote.dt_modified),
            'contact': Contact.objects.get(id=quote.contact_id),
            'company_name': getattr(settings, 'COMPANY_NAME', 'WebClerk3'),
        }

        subject = cls.subject("Quote Submitted", quote)

        return cls.send_transaction_email(
            'quote_submitted',
            subject,
            recipient_emails,
            context
        )

    @classmethod
    def send_order_created_notification(cls, order: Order) -> bool:
        """Send notification when an order is created."""
        if not getattr(settings, 'EMAIL_NOTIFICATIONS_ENABLED', True):
            return False
        if not getattr(settings, 'EMAIL_ORDER_CREATED_ENABLED', True):
            return False

        recipient_emails = cls.get_recipient_emails(order.contact_id)
        if not recipient_emails:
            return False

        context = {
            'order': order,
            'when': cls.when(order.dt_created),
            'contact': Contact.objects.get(id=order.contact_id),
            'company_name': getattr(settings, 'COMPANY_NAME', 'WebClerk3'),
        }

        subject = cls.subject("Order Created", order)

        return cls.send_transaction_email(
            'order_created',
            subject,
            recipient_emails,
            context
        )

    @classmethod
    def send_invoice_sent_notification(cls, invoice: Invoice) -> bool:
        """Send notification when an invoice is sent."""
        if not getattr(settings, 'EMAIL_NOTIFICATIONS_ENABLED', True):
            return False
        if not getattr(settings, 'EMAIL_INVOICE_SENT_ENABLED', True):
            return False

        recipient_emails = cls.get_recipient_emails(invoice.contact_id)
        if not recipient_emails:
            return False

        # The invoice's terms as its ledger reads them (its ida, else the company default).
        # It read invoice.term — a field no invoice had — so every email said "Net 30".
        from apps.accounts.services.terms_ledger import resolve_term
        term = resolve_term(invoice)
        terms = term.description or term.ida

        context = {
            'invoice': invoice,
            'when': cls.when(invoice.dt_modified),
            'contact': Contact.objects.get(id=invoice.contact_id),
            'company_name': getattr(settings, 'COMPANY_NAME', 'WebClerk3'),
            'terms': terms,
        }

        subject = cls.subject("Invoice Sent", invoice)

        return cls.send_transaction_email(
            'invoice_sent',
            subject,
            recipient_emails,
            context
        )

    @classmethod
    def send_cash_received_notification(cls, cash: Cash) -> bool:
        """Send notification when a cash entry is received."""
        if not getattr(settings, 'EMAIL_NOTIFICATIONS_ENABLED', True):
            return False
        if not getattr(settings, 'EMAIL_CASH_RECEIVED_ENABLED', True):
            return False

        recipient_emails = cls.get_recipient_emails(cash.contact_id)
        if not recipient_emails:
            return False

        context = {
            'cash': cash,
            'contact': Contact.objects.get(id=cash.contact_id),
            'company_name': getattr(settings, 'COMPANY_NAME', 'WebClerk3'),
        }

        subject = "Payment Received - Thank You"

        return cls.send_transaction_email(
            'cash_received',
            subject,
            recipient_emails,
            context
        )