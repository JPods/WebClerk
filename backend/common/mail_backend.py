"""The mail server behind common/outbound_mail.py.

- The SMTP server and its login come from the active Connection with channel 'smtp'
  (config.endpoint = host, config.port, config.use_tls; encryption.credentials
  username/password). No key in .env or a Setting (Bill, 2026-09-18).
- It takes only what outbound_mail.send hands it. Anything else (a library, Django's own error
  mail, a new module that mails by itself) is refused, because nothing decided who may receive it.
"""
from __future__ import annotations

import logging

from django.core.mail.backends.smtp import EmailBackend as SMTPBackend

from common.outbound_mail import PASSED

logger = logging.getLogger(__name__)


class NotThroughOutboundMail(Exception):
    """A message that did not come from common.outbound_mail.send."""


class ConnectionEmailBackend(SMTPBackend):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._configured = False

    def _configure(self):
        if self._configured:
            return
        from apps.sync.services.connections import active_connection, credentials
        conn = active_connection('smtp')           # raises ConnectionUnavailable — fail visibly
        cfg = conn.config or {}
        creds = credentials(conn)
        self.host = cfg.get('endpoint') or self.host
        self.port = int(cfg.get('port') or self.port)
        self.use_tls = bool(cfg.get('use_tls', True))
        self.use_ssl = False if self.use_tls else self.use_ssl
        self.username = creds.get('username') or ''
        self.password = creds.get('password') or ''
        self._configured = True

    def open(self):
        self._configure()
        return super().open()

    def send_messages(self, email_messages):
        messages = list(email_messages or [])
        for message in messages:
            if not getattr(message, PASSED, False):
                logger.error('[MAIL] refused, it did not come through common/outbound_mail.py: %s', message.subject)
                if self.fail_silently:
                    return 0
                raise NotThroughOutboundMail('Email is sent with common.outbound_mail.send only.')
        return super().send_messages(messages)
