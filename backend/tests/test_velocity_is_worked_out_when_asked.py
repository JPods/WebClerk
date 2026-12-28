"""The weekly velocity job stores nothing (L7b-004): it made an ItemUsage row for up to twenty items, and the
stock bounds count each such row as a month in which nothing sold."""
import pytest

from apps.ai_assistant.tasks import velocity_task
from apps.products.models import Item, ItemUsage


@pytest.mark.django_db
def test_the_weekly_job_reports_velocity_and_writes_no_usage():
    item = Item.objects.create(name='Oak chair', sku='VEL-1', price={'base': 100}, cost={'last': 60},
                               quantity={'on_hand': 4, 'on_so': 2})
    before = list(ItemUsage.objects.values_list('pk', 'metrics'))
    report = velocity_task()['velocity']
    assert item.pk in [row['pk'] for row in report['top_velocity']]
    assert list(ItemUsage.objects.values_list('pk', 'metrics')) == before
