"""The weekly duplicate scan counts and changes nothing. It had an extraction beside it that deleted records
by queryset, without the delete door and without moving what named them (second review of fix/s2-records)."""
import pytest

from apps.ai_assistant.services.dedup import DedupService
from apps.ai_assistant.tasks import dedup_scan_task
from apps.core.models import Contact
from apps.orgs.models import Customer, OrgBase
from apps.sync.models import Bundle

pytestmark = pytest.mark.django_db


def test_the_weekly_scan_reads_every_kind_and_removes_nothing():
    for name in 'WL':
        Customer.objects.create(company=name, email='same@example.com')
        Contact.objects.create(name_first='Pat', email=f'{name}@example.com')
    before = [list(m.objects.order_by('pk').values()) for m in (OrgBase, Contact, Bundle)]
    found = dedup_scan_task()
    assert found['orgbase']['total_duplicates'] == 1 and found['contact']['groups_found'] == 0
    assert [list(m.objects.order_by('pk').values()) for m in (OrgBase, Contact, Bundle)] == before


def test_the_service_offers_the_scan_only():
    assert {name for name in vars(DedupService) if not name.startswith('_')} == {'scan_model', 'scan_all'}
