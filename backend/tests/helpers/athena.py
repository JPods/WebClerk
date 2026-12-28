"""Every document is cleared through Athena (Bill, 2026-11-29): tests that download run her pass."""
from django.conf import settings

ATHENA = 'athena@tests.internal'


def athena_clears():
    """Run Athena's pass as her login, so held and legacy files with a stored file are stamped."""
    from apps.core.models import Contact
    from apps.docs.services import athena_pass
    from apps.docs.services import document_sanitizer as san
    from unittest import mock
    settings.ATHENA_WC_EMAIL = ATHENA
    Contact.objects.get_or_create(email=ATHENA, defaults={'role': 'agent', 'config': {'agent': {'key': 'athena'}}})
    with mock.patch.object(san, 'clamav_scan', return_value=('clean', [])):
        return athena_pass.run()
