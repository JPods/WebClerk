"""L2c-008: a read of an item's or a customer's GL accounts that fails stops the posting; it used to be
swallowed, and the entry went to the company's accounts as if none were named."""
import pytest

from apps.accounts.services.journalize import _get_item_gls, _get_org_gl_override

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('read, args, model', [
    (_get_item_gls, (1,), 'products.Item'), (_get_org_gl_override, (1, 'ar'), 'orgs.OrgBase')])
def test_a_failed_read_is_raised(monkeypatch, read, args, model):
    from django.apps import apps
    from django.db import OperationalError

    def broken(*_a, **_k):
        raise OperationalError('the connection went away')
    manager = type(apps.get_model(model).objects)
    monkeypatch.setattr(manager, 'filter', broken)
    monkeypatch.setattr(manager, 'get', broken)
    with pytest.raises(OperationalError):
        read(*args)


def test_a_record_that_is_gone_names_no_account():
    assert _get_item_gls(999999999) == {}
    assert _get_org_gl_override(999999999, 'ar') is None
