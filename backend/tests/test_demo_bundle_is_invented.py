"""The demo bundle is public with the repository and loads into installs that send mail: every
address in it is invented, and it carries no way to sign in (int1 review 6).

It held a real person's address on a customer and an order, three agent mailboxes on that order's
contact link, and the company's own general address in the profile. A demo install that sent an
order confirmation would have written to a real person. Invented addresses end `.fake`, which no
mail server delivers to.
"""
import json
import re
from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[1] / 'demo-bundle.json'
#: Anything shaped like a mailbox or a message id: local part, @, a dotted host.
ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
#: Keys whose value would be a way in.
SECRET_KEY = re.compile(r'passw|secret|api_?key|credential|private_key|(^|_)token$', re.IGNORECASE)


def _values(node, key='', path=''):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _values(v, k, f'{path}.{k}')
    elif isinstance(node, list):
        for v in node:
            yield from _values(v, key, path)
    else:
        yield key, path, node


def test_every_address_in_the_demo_bundle_ends_fake():
    text = BUNDLE.read_text()
    real = sorted({found.split('@', 1)[1].lower() for found in ADDRESS.findall(text)
                   if not found.lower().endswith('.fake')})
    assert not real, f'addresses at {len(real)} host(s) that are not .fake: {real[:10]}'
    assert len(ADDRESS.findall(text)) > 500                       # the pattern still finds the demo's addresses


def test_the_demo_bundle_holds_no_password_and_no_secret():
    bundle = json.loads(BUNDLE.read_text())
    found = [path for key, path, value in _values(bundle)
             if SECRET_KEY.search(key) and value not in (None, '', False) and not str(value).startswith('!')]
    assert not found, found[:10]
    passwords = [value for key, _path, value in _values(bundle) if key == 'password']
    assert passwords and all(str(value).startswith('!') for value in passwords)      # Django's unusable mark


def test_the_demo_bundle_makes_no_superuser_and_no_staff_login():
    bundle = json.loads(BUNDLE.read_text())
    raised = [path for key, path, value in _values(bundle)
              if (key in ('is_superuser', 'is_staff') and value not in (False, None, 0, ''))
              or (key == 'role' and str(value).strip().lower() == 'superuser')]
    assert not raised, raised[:10]
    contacts = bundle['data']['core.Contact']
    assert len(contacts) > 50 and all(c.get('is_superuser') is False for c in contacts)


# ── names and the company (Q665) ──────────────────────────────────────────────────────────────
# Owner, 2026-12-25: "Use Demo Company and www.demo.fake, etc..." The bundle named the owner on a
# customer, a message and about twenty documents, three people with his surname, his personal AI
# on an agent contact, and the real company, its city and its website in the profile (the w10
# review, 5). The other shipped bundles carried the same company profile, the root one with a
# street address and a tax id.
import pytest

BACKEND = BUNDLE.parent
SHIPPED = {'backend/init-bundle.json': BACKEND / 'init-bundle.json',
           'backend/settings-bundle.json': BACKEND / 'settings-bundle.json',
           'backend/demo-bundle.json': BUNDLE,
           'settings-bundle.json': BACKEND.parent / 'settings-bundle.json'}
#: What is not invented: the owner's company, his surname and his personal AI, as whole words.
REAL = re.compile(r'jpods|\bjames\b|\ballie\b', re.IGNORECASE)
#: The owner's first name where it names a person: before a surname, a number or a role, or after
#: a word that takes a person. "Bill To" and "bill of material" are not that. Not held here: the
#: product's own "Questions for Bill" pipeline (seed_bill_questions.py), a saved search and a
#: select value that every bundle carries; renaming it is a product decision, asked of the owner.
REAL_FIRST_NAME = re.compile(r'\bBill (?:[A-Z][a-z]+\b(?<! To)(?<! Of)|\d)|\b(?:by|Hi|Dear) Bill\b|\bBill (?:called|confirmed|will)\b')
#: Streets that exist, which the demo's addresses were written on.
REAL_STREETS = re.compile(r'\b(?:[NSEW]|NW|NE|SW|SE) (?:\d+(?:st|nd|rd|th)|[A-Z][a-z]+) (?:St|Ave|Pl|PL)\b|Hennepin|Cantrell|Stanley Dr')


def _company(path):
    return next(s for s in json.loads(path.read_text())['settings'] if s.get('purpose') == 'wc:company_profile')['config']


@pytest.mark.parametrize('name', SHIPPED)
def test_every_shipped_bundles_company_is_the_demo_company(name):
    config = _company(SHIPPED[name])
    company = config['company']
    assert (company['name'], company['legal_name'], company['website']) == ('Demo Company', 'Demo Company', 'www.demo.fake')
    assert company['email'].endswith('.fake') and company['tax_id'] == ''
    assert company.get('phone', '') == '' or '555' in company['phone']
    assert company['address']['city'] == 'Demo City' and 'Demo City' in company['address_full']
    assert all('Demo' in company[key] for key in ('address_receiving',) if key in company)
    assert not any(config.get('logos', {}).values())                 # no one's logo: the install adds its own


@pytest.mark.parametrize('name', SHIPPED)
def test_no_shipped_bundle_names_the_owners_company_surname_or_personal_ai(name):
    found = sorted({match.lower() for match in REAL.findall(SHIPPED[name].read_text())})
    assert not found, found


def test_the_demo_bundles_people_and_streets_are_invented():
    data = json.dumps(json.loads(BUNDLE.read_text())['data'], ensure_ascii=False)
    assert not REAL_FIRST_NAME.findall(data), sorted(set(REAL_FIRST_NAME.findall(data)))[:10]
    assert not REAL_STREETS.findall(data), sorted(set(REAL_STREETS.findall(data)))[:10]
    assert 'Avery Sample' in data and 'Demo Company' in data          # what stands in their place
    assert not re.search(r'1-800-[A-Z]', data)                        # every phone is a 555 number
