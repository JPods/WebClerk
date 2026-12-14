"""A handler defined inside a function is held by nothing but its signal.

Django connects handlers by weak reference. Under DEBUG a cache inside Django happens to hold
every connected function, so a nested handler lives; with DEBUG off nothing holds it, it is
collected as its defining function returns, and the signal silently loses it. That is how a live
instance saved order lines with no totals, no header links and no stock movement (2026-12-14)
while every test passed. A nested handler must be connected with weak=False.
"""
import weakref

from django.db.models import signals

SIGNALS = ('pre_save', 'post_save', 'pre_delete', 'post_delete', 'm2m_changed')


def test_no_nested_handler_is_held_only_weakly():
    weak = []
    for name in SIGNALS:
        for entry in getattr(signals, name).receivers:
            ref = entry[1]
            if not isinstance(ref, weakref.ReferenceType):
                continue
            handler = ref()
            if handler is not None and '<locals>' in getattr(handler, '__qualname__', ''):
                weak.append(f'{name}: {handler.__module__}.{handler.__qualname__}')
    assert not weak, 'connect these with weak=False:\n' + '\n'.join(sorted(weak))


def test_an_order_line_still_has_its_handlers_when_debug_holds_nothing():
    import gc
    from django.utils.inspect import _get_func_parameters
    from apps.transactions.models import OrderLine
    _get_func_parameters.cache_clear()          # what DEBUG=False looks like: nothing else holds them
    gc.collect()
    names = {getattr(r, '__name__', '') for r in signals.post_save._live_receivers(OrderLine)[0]}
    assert {'update_totals_on_save', 'maintain_header_links', 'line_saved'} <= names
