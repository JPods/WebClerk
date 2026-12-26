"""A new install is not seeded a `jpods` campaign (review of fix/w7, C1): the JPods app left
WebClerk (Q643) and nothing writes that source name. Migration 0081 made one for every value our
code writes; 'jpods' is off that list. A database that stores the value on a record keeps it listed."""
import importlib

import pytest
from django.apps import apps as django_apps

from apps.core.models import Contact
from apps.support.models import Campaign

pytestmark = pytest.mark.django_db
migration = importlib.import_module('apps.core.migrations.0081_campaigns_are_the_source_name_list')


def _names_made_on_an_empty_list():
    Campaign.objects.all().delete()
    migration.make_campaigns(django_apps, None)
    return set(Campaign.objects.values_list('name', flat=True))


def test_a_new_install_gets_no_jpods_campaign():
    assert 'jpods' not in migration.CODE_WRITES
    Contact.objects.filter(source_name='jpods').update(source_name='')
    names = _names_made_on_an_empty_list()
    assert 'jpods' not in names
    assert {'web inquiry', 'instance agent', 'direct', 'other'} <= names     # the rest is as it was


def test_a_database_that_stores_the_value_keeps_it_listed():
    Contact.objects.create(email='from-jpods@example.com', source_name='jpods')
    assert 'jpods' in _names_made_on_an_empty_list()
