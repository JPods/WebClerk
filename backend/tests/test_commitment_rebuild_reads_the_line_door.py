"""The commitment rebuild expects what the line door committed, line by line: an open build's parts
and scrap commit nothing until Complete (Bill, 2026-12-24, Q559), so only the made item is on_wo.
It added every work order line's remaining, and --apply posted a negative on_wo on each part (L4a-001).
"""
import pytest

from tests.test_workorder_build import _bom, _item, _q, _run, _wo, cart  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db


def _gaps(*items):
    from apps.products.management.commands.rebuild_commitment_buckets import commitment_gaps
    return [g for i in items for g in commitment_gaps(i.pk)]


@pytest.mark.parametrize('depth', [1, 0])
def test_an_open_expanded_build_shows_no_gap_on_its_parts(cart, depth):
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=depth)
    assert wo.lines.filter(line_type__in=('consume', 'scrap')).exists()
    assert _q(cart['cart'], 'on_wo') == 10
    assert _gaps(*cart.values()) == []


def test_apply_posts_nothing_on_the_parts_of_an_open_build(cart, backup_file):
    from django.core.management import call_command
    from apps.core.models import Pending
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=1)
    before = Pending.objects.count()
    call_command('rebuild_commitment_buckets', '--apply', '--backup', backup_file)
    assert Pending.objects.count() == before
    assert (_q(cart['wheel'], 'on_wo') or 0, _q(cart['cart'], 'on_wo')) == (0, 10)


def test_apply_takes_away_the_false_figure_an_earlier_apply_left(cart, backup_file):
    from django.core.management import call_command
    from apps.core.models import Pending
    wo, line = _wo(cart['cart'], 10)
    _run('expand', wo, line_id=line.pk, depth=1)
    Pending.objects.create(model_name='item', record_id=str(cart['wheel'].pk), purpose='inventory-qty-change',
                           changes={'on_wo': -40})
    assert _q(cart['wheel'], 'on_wo') == -40
    call_command('rebuild_commitment_buckets', '--apply', '--backup', backup_file)
    assert _q(cart['wheel'], 'on_wo') == 0


def test_a_count_work_order_commits_nothing(cart):
    from tests.test_stock_count_workorder import _count, _count_wo
    _count(_count_wo(), cart['wheel'], 38)
    assert _gaps(cart['wheel']) == []
