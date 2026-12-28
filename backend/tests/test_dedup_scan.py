"""Alice's weekly duplicate scan: it runs, reads real fields, and only flags (Bill: Alice flags; she
does not merge or delete before a person reviews).

Until 2026-12-20 the scan named orgs.Contact (Contact is core.Contact) and failed every run since it
was first scheduled (2026-09-27), and three rules read fields no model has, which read as "none found".
"""
import pytest

from apps.ai_assistant.models.alice import AliceObservation
from apps.ai_assistant.services import dedup
from apps.ai_assistant.tasks import dedup_scan_task
from apps.core.models import Contact
from apps.orgs.models import OrgBase
from apps.products.models import Item

pytestmark = pytest.mark.django_db


def test_every_rule_names_a_real_model_and_attribute():
    dedup.check_rules()
    for name in dedup.DEDUP_MODELS:
        dedup.model_of(name)


def test_a_rule_naming_a_missing_field_stops_the_scan(monkeypatch):
    monkeypatch.setitem(dedup.RULES, 'item', [('upc', 'the same UPC', (('upc', dedup._same),), 'high')])
    with pytest.raises(ValueError, match="'upc'"):
        dedup.scan_model('item')


def test_the_task_flags_each_group_and_changes_no_record():
    a = Contact.objects.create(email='twin@example.test', name_first='Ann', name_last='Twin', is_active=True)
    b = Contact.objects.create(email='other@example.test', name_first='Ann', name_last='Twin', is_active=True)
    # A login email is one contact's; an import can still leave two with it, which is what this finds.
    Contact.objects.filter(pk=b.pk).update(email='TWIN@example.test ')
    org1 = OrgBase.objects.create(company='Same Name Co', org_type='customer', is_active=True)
    org2 = OrgBase.objects.create(company='same name co', org_type='vendor', is_active=True)
    i1 = Item.objects.create(name='Widget', sku='DEDUP-SKU-1', vendor_id=org2.pk)
    i2 = Item.objects.create(name='widget ', sku='DEDUP-SKU-2', vendor_id=org2.pk)
    before = {M: M.objects.filter(is_active=True).count() for M in (Contact, OrgBase, Item)}

    result = dedup_scan_task()

    assert result['contact']['groups_found'] >= 1 and result['orgbase']['groups_found'] >= 1
    assert result['item']['groups_found'] >= 1
    after = {M: M.objects.filter(is_active=True).count() for M in (Contact, OrgBase, Item)}
    assert after == before, "nothing is merged, deactivated or deleted"
    for ids, model in (((a.pk, b.pk), 'contact'), ((org1.pk, org2.pk), 'orgbase'), ((i1.pk, i2.pk), 'item')):
        key = f"duplicate_{model}_{'_'.join(str(i) for i in sorted(ids))}"
        obs = AliceObservation.objects.get(dedup_key=key)
        assert not obs.resolved and 'Nothing was merged' in obs.detail
    org_obs = AliceObservation.objects.get(dedup_key=f"duplicate_orgbase_{org1.pk}_{org2.pk}")
    assert set((org_obs.refs or {}).get('links', {})) == {'customer', 'vendor'}

    # The next week's run does not flag the same records again while the first is open.
    made = AliceObservation.objects.count()
    dedup_scan_task()
    assert AliceObservation.objects.count() == made
