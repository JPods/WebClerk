"""Contact Paste (Bill, 2027-01-02) is a fixed page: it sorts in the browser, and every call it makes is one wcapi
answers. The page's own sorting and sending are tested in frontend/src/pages/admin/contactPaste.test.ts."""
import json

import pytest

from apps.communications.models import Address, Phone
from tests.test_bundle_rows_are_held import _boss

pytestmark = pytest.mark.django_db


def _send(client, method, path, body=None):
    r = getattr(client, method)(path, json.dumps(body or {}), content_type='application/json')
    assert r.status_code < 300, r.content
    return r.json()['data']


def test_the_page_is_served_and_the_server_has_no_parser(client):
    r = client.get('/tools/contact_paste.html')
    assert r.status_code == 200 and b'<title>Contact Paste' in b''.join(r.streaming_content)
    assert client.post('/wcapi/ai/contact/parse/', {}, content_type='application/json').status_code == 404


def test_its_calls_make_a_contact_with_a_phone_and_an_address_and_find_it_again(client, django_user_model):
    _boss(client, django_user_model)
    made = _send(client, 'post', '/wcapi/contact/')['id']
    _send(client, 'put', f'/wcapi/contact/{made}/', {'name_first': 'Zz Ann', 'name_last': 'Lee', 'email': 'zz-ann@example.com'})
    for model, values in (('phone', {'number': '612-555-1234'}),
                          ('address', {'address1': '12 Main St', 'city': 'St. Paul', 'state': 'MN', 'zip': '55101', 'country': 'US'})):
        pk = _send(client, 'post', f'/wcapi/{model}/')['id']
        _send(client, 'put', f'/wcapi/{model}/{pk}/', {'contact_id': made, **values})
    assert Phone.objects.filter(contact_id=made).count() == Address.objects.filter(contact_id=made, city='St. Paul').count() == 1
    for query in ({'email__iexact': 'ZZ-Ann@example.com'}, {'name_first__iexact': 'zz ann', 'name_last__iexact': 'LEE'}):
        found = client.get('/wcapi/contact/', {**query, 'limit': 5}).json()['data']['results']
        assert [c['id'] for c in found] == [made]
