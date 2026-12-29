import os

# Ensure Django settings are configured for test imports that access settings at import-time
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "webclerk3_api.settings")

# Do not call django.setup() here — let pytest-django manage Django setup and test DB creation.

# All former shell-script exclusions have been deleted.
# If new non-test files appear, add them here.


import errno
import ipaddress
import socket

import pytest


# ── no test reaches the network ─────────────────────────────────────────
# Nothing stopped a test from making a request, and the suite once passed only because a live
# WC_HQ, named in the .env of whoever ran it, answered (review of fix/w13, P5). From the moment
# this file is read, a connection that would leave this machine is refused where it is made, a
# name is looked up nowhere, and the test that tried is failed by name. A test that needs a
# sender puts a stand-in in its place (monkeypatch), or names a host under .invalid.

class NetworkRefused(OSError):
    """A test tried to connect to an address that is not this machine."""


_network_attempts: list[str] = []
#: Names that are never a real host (RFC 2606, RFC 6761): resolved to nothing, and no attempt.
_RESERVED_NAMES = ('.invalid', '.test', '.example', '.localhost')
_real_getaddrinfo, _real_connect, _real_connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex


def _address(host):
    if isinstance(host, bytes):
        host = host.decode('ascii', 'replace')
    try:
        return ipaddress.ip_address(str(host).split('%')[0].strip('[]'))
    except ValueError:
        return None


def _this_machine(host) -> bool:
    if host in (None, '', b'') or str(host).lower() == 'localhost':
        return True
    address = _address(host)
    return address is not None and address.is_loopback


def _getaddrinfo(host, *args, **kwargs):
    if _this_machine(host) or _address(host) is not None:     # an address is not looked up; connect judges it
        return _real_getaddrinfo(host, *args, **kwargs)
    name = host.decode('ascii', 'replace') if isinstance(host, bytes) else str(host)
    if not name.lower().rstrip('.').endswith(_RESERVED_NAMES):
        _network_attempts.append(name)
    raise socket.gaierror(socket.EAI_NONAME, f'{name}: a test looks no name up off this machine')


def _refuse_or(real):
    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and not _this_machine(address[0]):
            _network_attempts.append(str(address[0]))
            raise NetworkRefused(errno.ENETUNREACH, f'{address[0]}: a test makes no network request')
        return real(self, address)
    return connect


socket.getaddrinfo = _getaddrinfo
socket.socket.connect = _refuse_or(_real_connect)
socket.socket.connect_ex = _refuse_or(_real_connect_ex)


def take_network_attempts() -> list[str]:
    """What has been tried since this was last asked, and forget it."""
    tried = list(_network_attempts)
    _network_attempts.clear()
    return tried


def fail_if_the_network_was_tried(test_id: str) -> None:
    tried = take_network_attempts()
    if tried:
        raise AssertionError(
            f'{test_id} tried to reach {", ".join(sorted(set(tried)))}. A test makes no network request: nothing '
            f'was sent. Put a stand-in where the request is made (monkeypatch), or name a host under .invalid.')


@pytest.fixture(autouse=True)
def _no_test_reaches_the_network(request):
    yield
    fail_if_the_network_was_tried(request.node.nodeid)


# Every command is held to the models its registration says it writes (tests/command_writes.py).
pytest_plugins = ['tests.command_writes']


def _ensure_company_profile():
    """Company profile with the standard ida sequences and default Terms.
    Transaction documents cannot be numbered, or invoices given a due date, without them."""
    import copy
    from apps.core.models import Setting
    from apps.accounts.models import Term
    from common.ida import DEFAULT_SEQUENCES

    company = Setting.objects.filter(purpose="wc:company_profile").first() or Setting(
        ida="company-profile", name="Company Profile", purpose="wc:company_profile", scope="system", config={})
    config = dict(company.config or {})
    if company.pk and "sequences" in config and "receivables" in config:
        return
    config.setdefault("sequences", copy.deepcopy(DEFAULT_SEQUENCES))
    # Receivables need a default Term: an invoice without terms must still get a due date.
    config.setdefault("receivables", {"default_term": "N30"})
    # As every package ships it: a card is charged only in the currency the amounts are kept in (Q791).
    config.setdefault("exchange_rates", {"base_currency": "USD", "rates": {}})
    Term.objects.get_or_create(ida="N30", defaults={"name": "N30", "description": "Net 30 Days", "days_due": 30, "is_active": True})
    Term.objects.get_or_create(ida="DOR", defaults={"name": "DOR", "description": "Due on Receipt", "days_due": 0, "is_active": True})
    company.config = config
    company._setting_create_authorized = True
    company.save()


def _ensure_model_access():
    """Every model starts with the install defaults: superuser/admin/agent lists.

    Positive lists: a database with no wc:model access shows nothing, even to a
    superuser. A new install gets these from seed_model_definitions; the test
    database gets the same, from the same function (access.default_access).
    """
    from apps.core.constants.model_registry import MODEL_REGISTRY
    from apps.core.models import Setting
    from apps.core.services import access

    if Setting.objects.filter(purpose="wc:model", config__access__roles__has_key="superuser").exists():
        return
    for meta in MODEL_REGISTRY.values():
        key = meta.key
        try:
            acc = access.default_access(key)
        except Exception:
            continue          # a registry entry with no Django model has no leaves
        s = Setting.objects.filter(purpose="wc:model", parent_model=key).first() or Setting(
            purpose="wc:model", parent_model=key, ida=f"wc-model-{key}", name=f"{key} model", config={})
        config = dict(s.config or {})
        config["access"] = acc
        s.config = config
        s._setting_create_authorized = True
        s.save()
    access.clear_cache()


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """Created once at database setup so Django TestCase classes (setUpTestData) see it too."""
    with django_db_blocker.unblock():
        _ensure_company_profile()
        _ensure_model_access()


@pytest.fixture(autouse=True)
def _company_profile_after_flush(request):
    """transaction=True tests flush the database after each test, which removes the
    company profile; restore it before any test that uses the database."""
    marker = request.node.get_closest_marker("django_db")
    uses_db = marker is not None or {"db", "transactional_db"} & set(request.fixturenames)
    if not uses_db:
        return
    request.getfixturevalue("transactional_db" if (marker and marker.kwargs.get("transaction")) else "db")
    _ensure_company_profile()
    _ensure_model_access()


@pytest.fixture(scope='session', autouse=True)
def _one_trusted_proxy_unless_the_test_says():
    """A test run stands behind one proxy of ours, whatever TRUSTED_PROXY_HOPS the .env of whoever
    runs it says (a development machine says 0). The address tests and the rate limits read this;
    a test that needs another number overrides both settings itself (test_client_address._hops)."""
    from django.conf import settings
    from django.test import override_settings
    one = override_settings(TRUSTED_PROXY_HOPS=1, REST_FRAMEWORK={**settings.REST_FRAMEWORK, 'NUM_PROXIES': 1})
    one.enable()
    yield
    one.disable()
