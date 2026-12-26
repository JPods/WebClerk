"""A seed writes past the save door. What it writes must be what the door would take: a key no schema
declares is refused at the record's next save, and conform_envelopes deletes it."""
from collections import Counter

import pytest
from django.apps import apps
from django.core.management import call_command
from django.db import router

from apps.core.services.row_refusals import _schema_name
from apps.core.services.save_envelope import validate_envelope


def _models():
    """Those of this installation's own database: conversion and web serving keep theirs elsewhere."""
    return [M for M in apps.get_models() if M._meta.managed and not M._meta.proxy and router.db_for_read(M) == 'default']


def _ids():
    return {(M._meta.label, pk) for M in _models() for pk in M._base_manager.values_list('pk', flat=True)}


def _undeclared(before=()):
    """{(model, field, message): rows} of every record not in ``before``."""
    found = Counter()
    for Model in _models():
        if not hasattr(Model, 'config'):
            continue
        label = Model._meta.label
        for obj in Model._base_manager.all():
            if (label, obj.pk) in before:
                continue
            for v in validate_envelope(obj, _schema_name(label, {'org_type': getattr(obj, 'org_type', '')})):
                found[label, v['field'], v['message']] += 1
    return dict(found)


@pytest.mark.django_db
@pytest.mark.parametrize('seed', ['seed_report_templates', 'seed_contact_templates', 'seed_admin_tool_reports'])
def test_a_seed_writes_only_what_is_declared(seed):
    here = _ids()
    call_command(seed)
    assert _undeclared(here) == {}
