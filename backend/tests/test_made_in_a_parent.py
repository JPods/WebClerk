"""Every panel pair: a record made inside another is born belonging to it (Bill, 2026-12-08:
"review every model.form/detail and all panels and dialogs to assure we have uniform behaviors").

The standard tabs of every form are contacts, qa, actions, touches, documents; an org also lists
purchases. For each parent model and each of those, `new` with ``_parent: {model, id}`` must
set the new record's own field for the parent, or its generic parent pair, or list each record
in the other's refs.links. A pair the door refuses is a fault in a model's schema, found here and not by a user.
"""
import pytest

from apps.core.services import verbs
from apps.core.services.behaviours import behaviour_for
from apps.core.services.door import Actor, resolve_model
from apps.core.services.new import _own_field

pytestmark = pytest.mark.django_db

PARENTS = ('customer', 'vendor', 'contact', 'item', 'project', 'action',
           'quote', 'order', 'invoice', 'purchase', 'receipt', 'workorder', 'cash')
CHILDREN = ('contact', 'action', 'touch', 'document', 'question_answer')


def _new(model, payload=None):
    return verbs.run(Actor.system(), 'new', model, dict(payload or {})).obj


def _parent(key):
    """A parent record made the way a user makes one. Orgs need their type; the rest are empty."""
    if key in ('customer', 'vendor'):
        from apps.orgs.models import OrgBase
        return OrgBase.objects.create(company=f'Parent {key}', org_type=key)
    parent = _new(key)
    if _own_field(type(parent), 'customer') is not None:
        # A document a contact can be made in has its customer (new.PARENT_MUST_GIVE).
        from apps.orgs.models import OrgBase
        type(parent).objects.filter(pk=parent.pk).update(
            customer_id=OrgBase.objects.create(company='Its customer', org_type='customer').pk)
    return parent


@pytest.mark.parametrize('parent_key', PARENTS)
@pytest.mark.parametrize('child_key', CHILDREN)
def test_a_record_made_in_a_parent_belongs_to_it(parent_key, child_key):
    parent = _parent(parent_key)
    child = _new(child_key, {'_parent': {'model': parent_key, 'id': parent.pk}})
    child_cls = resolve_model(child_key)[0]
    own = _own_field(child_cls, parent_key)
    child = child_cls.objects.get(pk=child.pk)
    if own is not None:
        assert getattr(child, own.attname) == parent.pk
        return
    generic = behaviour_for(child_key).GENERIC_PARENT
    if generic:
        assert (getattr(child, generic[0]), getattr(child, generic[1])) == (parent_key, parent.pk)
        return
    listed = [e.get('id') for e in ((child.refs or {}).get('links') or {}).get(parent_key) or []]
    assert listed == [parent.pk], f'{child_key} lists its {parent_key}'
    parent = type(parent).objects.get(pk=parent.pk)
    back = [e.get('id') for e in ((parent.refs or {}).get('links') or {}).get(child_key) or []]
    assert child.pk in back, f'{parent_key} lists the {child_key} back'
