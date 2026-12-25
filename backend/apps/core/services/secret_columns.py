"""Which columns and tables hold secrets: the one list. The nightly export writes none of them
(management/commands/export_data.py; D3-05).

A column whose name looks like a secret is on one of the lists below, or tests/test_export_data.py
fails: whoever adds one says which it is. Names are Django labels, app.Model and app.Model.column.
"""
from __future__ import annotations

import re

#: Every row is a way in, or a record of one: the table is not exported at all.
TABLES = frozenset({
    'sessions.Session',                       # a signed-in browser
    'token_blacklist.OutstandingToken',       # refresh tokens, whole
    'token_blacklist.BlacklistedToken',
})

#: Not exported; the rest of the row is.
COLUMNS = frozenset({
    'core.Contact.password',
    'docs.ShareLink.token_hash',
    'sync.Bundle.encryption',
    'sync.Connection.encryption',
    'webserving.Company.athena_token',
    'webserving.Company.contact_password',
    'webserving.Company.email_verify_token',
})

#: Named like a secret and not one: exported. Each says what it is.
NOT_SECRET = {
    'ai_assistant.AliceObservation.dedup_key': 'finds a repeat of the same observation',
    'ai_assistant.Conversation.session_key': 'a label on a chat: no code signs anyone in by it',
    'ai_assistant.DocChunk.content_hash': 'tells whether a published document changed',
    'conversion.PassLog.llm_input_tokens': 'a count of words sent to a model',
    'conversion.PassLog.llm_output_tokens': 'a count of words it answered',
    'conversion.SourceFile.file_hash': 'tells whether an imported file changed',
    'core.Lesson.subject_key': 'names what a lesson is about',
    'django_celery_beat.PeriodicTask.routing_key': 'names a queue',
    'products.Variant.canonical_key': 'names a variant by its options',
    'transactions.TimeEntry.line_key': 'names a line of a time sheet',
}

LOOKS_SECRET = re.compile(r'token|passw|secret|key|hash|encrypt|credential', re.IGNORECASE)


def label(model) -> str:
    """app.Model of the table itself: a proxy reads the same rows, so it is held to the same list."""
    return model._meta.concrete_model._meta.label


def is_withheld_table(model) -> bool:
    return label(model) in TABLES


def withheld_columns(model) -> set:
    return {f.name for f in model._meta.concrete_fields if f'{label(model)}.{f.name}' in COLUMNS}


def undecided(models) -> list:
    """The columns that look like secrets and are on no list."""
    return sorted({name for model in models if not is_withheld_table(model)
                   for f in model._meta.concrete_fields if LOOKS_SECRET.search(f.name)
                   for name in [f'{label(model)}.{f.name}'] if name not in COLUMNS and name not in NOT_SECRET})
