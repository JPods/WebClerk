"""Mail merge reads a record; it never runs anything on it (S2-101, call step only)."""
from types import SimpleNamespace

from apps.communications.services.mail_merge import _merge_text, _resolve_field


class _Thing:
    def __init__(self):
        self.ran = False
        self.name = 'widget'
        self._hidden = 'kept back'
        self.config = {'colour': 'red'}
        self.owner = SimpleNamespace(pk=7, name='Ada')

    def act(self):
        self.ran = True
        return 'done'


def test_a_placeholder_reads_and_never_calls():
    thing = _Thing()
    assert _resolve_field(thing, 'act') == ''
    assert _resolve_field(thing, '_hidden') == ''
    assert _resolve_field(thing, 'owner.__class__') == ''
    assert _resolve_field({'go': thing.act}, 'go') == ''
    assert _merge_text('[{{record.act}}][{{act}}][{{name}}]', {'record': thing}) == '[][][widget]'
    assert thing.ran is False
    assert _resolve_field(thing, 'name') == 'widget'
    assert _resolve_field(thing, 'config.colour') == 'red'
    assert _resolve_field(thing, 'owner.name') == 'Ada'
    assert _resolve_field(thing, 'nothing') == ''
