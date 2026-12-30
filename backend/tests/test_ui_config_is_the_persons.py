"""A person's interface settings are saved on their own Contact, never on a fixed one.

Found 2026-11-14 building a person's own form layout: save_ui_config wrote to contact 8
whenever the browser named no contact, and the browser never names one. wcapi/manage now
passes the signed-in person (_acting_user_id).
"""
import pytest
from django.utils.crypto import get_random_string

from apps.core.services.ui_config import get_ui_config, save_ui_config


def _person(django_user_model, n):
    return django_user_model.objects.create_user(
        email=f'ui{n}@example.fake', password=get_random_string(20), role='admin',
        name_first='U', name_last=str(n))


@pytest.mark.django_db
def test_a_form_layout_is_kept_for_the_person_who_saved_it(django_user_model):
    one, two = _person(django_user_model, 1), _person(django_user_model, 2)
    columns = [{'title': 'bill_to', 'weight': 1.3, 'fields': [{'field': 'terms', 'label': 'terms'}]}]
    assert save_ui_config({'form': {'quote': {'columns': columns}}}, one.pk)['saved'] is True
    assert get_ui_config(one.pk)['form']['quote']['columns'] == columns
    assert 'form' not in get_ui_config(two.pk)
    # Back to the company's form: the person's own is dropped.
    save_ui_config({'form': {'quote': None}}, one.pk)
    assert get_ui_config(one.pk)['form']['quote'] is None


@pytest.mark.django_db
def test_nothing_is_saved_when_no_one_is_signed_in():
    assert save_ui_config({'theme': {'active': 'light'}}, None)['saved'] is False


@pytest.mark.django_db
def test_manage_saves_for_the_signed_in_person(client, django_user_model):
    from rest_framework.test import APIClient
    one, two = _person(django_user_model, 3), _person(django_user_model, 4)
    api = APIClient()
    api.force_authenticate(one)
    # The browser names no contact; even a contact_id sent by the client does not win.
    r = api.post('/wcapi/_manage/', {'action': 'save_ui_config',
                                    'params': {'config_ui': {'detail': {'default_view': 'admin'}},
                                               'contact_id': two.pk}}, format='json')
    assert r.status_code == 200, r.content
    one.refresh_from_db(); two.refresh_from_db()
    assert (one.config or {}).get('ui', {}).get('detail', {}).get('default_view') == 'admin'
    assert 'ui' not in (two.config or {})


@pytest.mark.django_db
def test_one_persons_saved_menu_is_not_shown_to_the_next_person(django_user_model):
    """Browser pass 2026-12-30, defect 12: the owner saved a side menu and sales, who had saved none, was shown it
    until the server restarted. The default was changed in place by the first person's read."""
    import copy
    from apps.core.services import ui_config
    shipped = copy.deepcopy(ui_config.DEFAULT_UI_CONFIG)
    owner, sales = _person(django_user_model, 5), _person(django_user_model, 6)
    assert get_ui_config(sales.pk) == shipped                       # before anyone saves
    menu = ['dashboard', 'adjust']
    save_ui_config({'navbar': {'dashboards': menu}, 'theme': {'dark': {'font': {'size': 18}}}}, owner.pk)
    assert get_ui_config(owner.pk)['navbar']['dashboards'] == menu
    assert get_ui_config(owner.pk)['theme']['dark']['font']['size'] == 18
    assert get_ui_config(sales.pk) == shipped                       # sales, who saved nothing, has the default
    assert get_ui_config(None) == shipped
    assert ui_config.DEFAULT_UI_CONFIG == shipped                   # and the default itself is as it was


@pytest.mark.django_db
def test_what_a_reader_does_with_an_answer_changes_nobody_elses(django_user_model):
    from apps.core.services import ui_config
    one, two = _person(django_user_model, 7), _person(django_user_model, 8)
    for answer in (get_ui_config(one.pk), get_ui_config(None), get_ui_config(10 ** 9)):
        answer['navbar']['dashboards'].append('mine')
        answer['theme']['dark']['colors']['text'] = '#000000'
    assert 'mine' not in get_ui_config(two.pk)['navbar']['dashboards']
    assert 'mine' not in ui_config.DEFAULT_UI_CONFIG['navbar']['dashboards']
    assert ui_config.DEFAULT_UI_CONFIG['theme']['dark']['colors']['text'] == '#ececec'


@pytest.mark.django_db
def test_two_people_at_the_door_each_read_their_own_menu(django_user_model):
    from rest_framework.test import APIClient
    owner, sales = _person(django_user_model, 9), _person(django_user_model, 10)

    def ask(person, action, params=None):
        api = APIClient()
        api.force_authenticate(person)
        answer = api.post('/wcapi/_manage/', {'action': action, 'params': params or {}}, format='json')
        assert answer.status_code == 200, answer.content
        return answer.json()['data']

    before = ask(sales, 'get_ui_config')['navbar']
    ask(owner, 'get_ui_config')
    ask(owner, 'save_ui_config', {'config_ui': {'navbar': {'dashboards': ['dashboard', 'adjust'], 'models': ['item']}}})
    assert ask(owner, 'get_ui_config')['navbar'] == {'dashboards': ['dashboard', 'adjust'], 'models': ['item']}
    assert ask(sales, 'get_ui_config')['navbar'] == before
