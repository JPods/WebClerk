"""The one writer of a document's quarantine state (config.quarantine).

The upload, the checks, Athena's clear and reject, her pass over legacy files and a stamp that failed at
download each wrote it with a model save or an update past the door (L7c-022). They keep it here: checked
against its schema, then saved through the door by the system, since no login may write it
(save.SERVER_KEPT_LEAVES). Who cleared or rejected is in the state itself.
"""
from __future__ import annotations

SOURCE = 'quarantine'


def keep(doc, quarantine: dict, **fields) -> dict:
    """Store ``quarantine`` whole on ``doc``, with the ``fields`` that go with it ('metadata.virus' as
    a dotted key is one path), and read the document back."""
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    from apps.docs.models.document_pydantic import DocumentQuarantine
    DocumentQuarantine(**quarantine)                 # a misspelt or unknown leaf stops here
    save_record(Actor.system(source=SOURCE), {'id': doc.pk, 'config.quarantine': quarantine, **fields},
                model_key='document')
    doc.refresh_from_db()
    return quarantine
