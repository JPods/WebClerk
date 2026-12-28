"""The nightly envelope analysis counts and changes nothing (L7b-108). It could rewrite refs, prefs and
metadata of every model from an old read, a journalized invoice's and a Setting's included."""
import inspect

import pytest
from django.forms.models import model_to_dict

from apps.ai_assistant import tasks
from apps.ai_assistant.services.json_optimizer import JSONOptimizer
from apps.orgs.models import Customer


@pytest.mark.django_db
def test_the_analysis_counts_and_writes_nothing(monkeypatch):
    from types import SimpleNamespace
    from django.apps import apps
    from apps.ai_assistant.services import json_optimizer
    real = [m for m in apps.get_models() if m._meta.managed]            # another test file declares one with no table
    monkeypatch.setattr(json_optimizer, 'apps', SimpleNamespace(get_models=lambda: real))
    row = Customer.objects.create(company='Envelope Co')
    Customer.objects.filter(pk=row.pk).update(refs={'keywords': ['Oak', 'oak'], 'links': {'item': []}},
                                              prefs={'kept': ''}, metadata={'history': {}})
    before = model_to_dict(Customer.objects.get(pk=row.pk))
    found = JSONOptimizer().analyze_model('customer')['issue_counts']
    assert found['duplicate_keywords'] and found['empty_link_list'] and found['empty_prefs_values']
    tasks.json_optimize_task(limit=5)
    assert model_to_dict(Customer.objects.get(pk=row.pk)) == before


def test_no_argument_turns_the_analysis_into_a_writer():
    assert not hasattr(JSONOptimizer, 'compact_all') and not hasattr(JSONOptimizer, 'compact_record')
    assert list(inspect.signature(tasks.json_optimize_task).parameters) == ['limit']
    assert 'dry_run' not in inspect.signature(tasks.full_intelligence_run).parameters
