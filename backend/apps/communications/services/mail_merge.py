"""The token fill of an emailed letter (Q627, Bill 2026-12-25: "Cut to token fill").

A letter is a Document (target_model 'template', 'letter' or 'email_template') whose subject and body
hold {{field}} placeholders. ``send_email`` fills them from one record and sends the letter. There is
no other merge: preview, merge without sending, and sending to many were withdrawn.

The fill reads and never calls, and it reads only what the sender could read on the record's own page:
the rows of record_serialize.visible_queryset and the leaves of field_projection.filter_response_data,
as the wcapi read does. It holds no rule of its own about what is secret. A placeholder that names
anything else refuses the whole letter by name; a letter is never sent with a hole in it.

All datetimes are UTC (Axiom 14).
"""
from __future__ import annotations

import copy
import logging
import re
import time
from typing import Any, Dict, List, Optional

from django.apps import apps as dj_apps
from django.conf import settings
from django.db import transaction
from django.utils.html import strip_tags

from apps.core.services.door import Refused
from common import outbound_mail

logger = logging.getLogger(__name__)

#: Everything between two braces is a placeholder, so one that names no field is refused, not mailed.
_PLACEHOLDER_RE = re.compile(r"\{\{([^{}]*)\}\}")
TEMPLATE_KINDS = ('template', 'letter', 'email_template')
#: The records a letter is about, and the parties on one it may also name ({{customer.company}}).
LETTER_MODELS = ('order', 'invoice', 'quote', 'purchase', 'cash', 'contact', 'customer', 'vendor',
                 'item', 'document', 'project')
PARTIES = ('customer', 'vendor', 'manufacturer', 'contact')


def _now_ms() -> int:
    return int(time.time() * 1000)


class _Readable:
    """One record as this actor reads it."""

    def __init__(self, actor, model_key: str, record_id):
        from apps.core.services.field_projection import filter_response_data
        from apps.core.services.record_serialize import to_dict, visible_queryset
        from apps.core.services.role_filter import get_allowed_fields
        self.model_key = model_key
        self.obj = visible_queryset(model_key, actor=actor)[1].filter(pk=record_id).first()
        if self.obj is None:
            raise Refused(404, 'not_found', f'{model_key} {record_id} not found',
                          {'model_name': model_key, 'id': record_id})
        self.data = filter_response_data(actor, model_key, to_dict(self.obj))
        self.viewed = frozenset(get_allowed_fields(actor, model_key, mode='view') or ())

    def text(self, path: str) -> Optional[str]:
        """The value at a dotted path, '' when it is empty, None when it is not one value this actor reads."""
        from apps.core.services.record_serialize import is_never_served
        if is_never_served(self.model_key, path):
            return None
        value: Any = self.data
        for part in path.split('.'):
            if not isinstance(value, dict) or part not in value:
                # A leaf the role views that this record does not carry is an empty one.
                return '' if path in self.viewed else None
            value = value[part]
        if isinstance(value, dict) or (isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value)):
            return None
        return '' if value is None else ', '.join(map(str, value)) if isinstance(value, list) else str(value)


class _Letter:
    """The placeholders of one letter, filled for one actor from one record."""

    def __init__(self, actor, record: _Readable):
        self.actor, self.record = actor, record
        self.parties: Dict[str, Optional[_Readable]] = {}
        self.unread: List[str] = []

    def party(self, name: str) -> Optional[_Readable]:
        """The record's customer, vendor, manufacturer or contact, or None when it names none."""
        if name not in self.parties:
            pk = getattr(self.record.obj, f'{name}_id', None)
            self.parties[name] = _Readable(self.actor, name, pk) if pk else None
        return self.parties[name]

    def _value(self, path: str) -> Optional[str]:
        if path == 'company_name':
            return getattr(settings, 'COMPANY_NAME', '') or getattr(settings, 'SITE_NAME', 'WebClerk')
        head, _, rest = path.partition('.')
        if head in PARTIES and rest and hasattr(self.record.obj, f'{head}_id'):
            party = self.party(head)
            return '' if party is None else party.text(rest)
        return self.record.text(path)

    def fill(self, text: str) -> str:
        def one(match):
            path = match.group(1).strip()
            value = self._value(path)
            if value is None:
                self.unread.append(path)
                return ''
            return value
        return _PLACEHOLDER_RE.sub(one, text or '')

    def recipient(self) -> str:
        """The email of the record's contact, else of its customer, else its own."""
        for name in ('contact', 'customer'):
            party = self.party(name)
            address = party.text('email') if party else ''
            if address:
                return address
        return self.record.text('email') or ''


def _filled(actor, template_id: int, record_model: str, record_id: int) -> tuple:
    """``(letter, subject, body)``, or a refusal that names every placeholder it could not fill."""
    if record_model not in LETTER_MODELS:
        raise Refused(400, 'letter_model', f'A letter is written about one of: {", ".join(LETTER_MODELS)}.',
                      {'model_name': record_model})
    template = _Readable(actor, 'document', template_id).obj
    if template.target_model not in TEMPLATE_KINDS:
        raise Refused(400, 'not_a_template', f'Document {template_id} is not a letter template.',
                      {'template_id': template_id, 'target_model': template.target_model})
    letter = _Letter(actor, _Readable(actor, record_model, record_id))
    subject = letter.fill((template.config or {}).get('subject') or template.name)
    body = letter.fill(template.body)
    if letter.unread:
        names = ', '.join('{{%s}}' % path for path in dict.fromkeys(letter.unread))
        raise Refused(400, 'placeholder_not_readable',
                      f'Not sent. The letter "{template.name}" names {names}, which is not one field of this '
                      f'{record_model} that your role may read. Correct the placeholder, or ask someone whose role '
                      f'reads it to send the letter.', {'placeholders': list(dict.fromkeys(letter.unread))})
    return letter, subject, body


def get_available_templates(
    model_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """List available letter/email templates.

    Args:
        model_name: optional filter by template's target model
            (stored in template.config.target_model)

    Returns:
        [{id, name, model_name, description}]
    """
    Document = dj_apps.get_model("docs", "Document")
    qs = Document.objects.filter(target_model__in=TEMPLATE_KINDS).order_by("name")

    templates = []
    for doc in qs:
        # Optional filter by target model
        if model_name:
            tmpl_data = doc.config or {}
            target = tmpl_data.get("target_model", "")
            if target and target.lower() != model_name.lower():
                continue

        templates.append({
            "id": doc.pk,
            "ida": getattr(doc, "ida", ""),
            "name": doc.name or "",
            "model_name": doc.target_model or "",
            "description": doc.description or "",
        })

    return templates


@transaction.atomic
def send_email(
    actor,
    template_id: int,
    record_model: str,
    record_id: int,
    to_email: Optional[str] = None,
    contact_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Fill the letter as ``actor`` reads the record, and send it (common/outbound_mail.py: on demo
    data, to the tester only).

    Args:
        actor: the person sending
        template_id: PK of the template Document
        record_model: model name of the target record
        record_id: PK of the target record
        to_email: override recipient email
        contact_id: optional contact to log against

    Returns:
        {sent, to, subject, dt_sent}, or {sent: False, to, subject, error, why}
    """
    letter, subject, body_html = _filled(actor, template_id, record_model, record_id)

    recipient = to_email or letter.recipient()
    if not recipient:
        raise ValueError("No recipient email available — provide to_email or ensure record has contact email")

    try:
        outcome = outbound_mail.send(subject=subject, text=strip_tags(body_html), to=[recipient], html=body_html)
    except Exception as e:
        logger.error("send_email failed: template=%s record=%s/%s: %s", template_id, record_model, record_id, e)
        return {
            "sent": False,
            "to": recipient,
            "subject": subject,
            "error": str(e),
        }
    if not outcome.sent:
        return {"sent": False, "to": recipient, "subject": subject,
                "error": outcome.message, "why": outcome.why}

    # Who received it: on demo data the tester, not the record's contact.
    received = ", ".join(outcome.to)
    dt_sent = _now_ms()

    # Log the send in the record's metadata.communications[]
    try:
        record = letter.record.obj
        meta = copy.deepcopy(getattr(record, "metadata", None) or {})
        comms = meta.setdefault("communications", [])
        if not isinstance(comms, list):
            comms = []
        comms.append({
            "type": "email",
            "template_id": template_id,
            "to": received,
            "subject": subject,
            "dt_sent": dt_sent,
            "contact_id": contact_id,
        })
        meta["communications"] = comms
        record.metadata = meta
        record.save(update_fields=["metadata", "dt_modified", "version"])
    except Exception as e:
        logger.warning("send_email: failed to log communication on record: %s", e)

    return {
        "sent": True,
        "to": received,
        "subject": subject,
        "dt_sent": dt_sent,
    }
