"""/wcapi/_bootstrap/ sends only the dotted paths listed for the user's role
(company profile config.bootstrap_exposure). Unlisted roles get nothing."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.core.models import Setting

PAY_TO = {"name": "Test Co Remittance", "address_full": "PO Box 9, Tulsa, OK 74101"}
PORTAL = ["currency.*", "company.name", "company.website", "company.phone", "company.email",
          "company.pay_to", "document_text.invoice_comment"]
EXPOSURE = {
    "staff": ["currency.*", "inventory.do_serial_nums", "costing.unit_cost_default",
              "company.name", "company.legal_name", "company.address_full", "company.email",
              "company.website", "company.phone", "document_text.invoice_comment"],
    "user_customer": PORTAL, "user_vendor": PORTAL, "user_manufacturer": PORTAL, "user_rep": PORTAL,
}


@pytest.fixture
def company_profile(db):
    s = Setting.objects.get(ida="company-profile", purpose="wc:company_profile")
    config = dict(s.config or {})
    config["bootstrap_exposure"] = EXPOSURE
    config["company"] = {"name": "Test Co", "legal_name": "Test Co LLC", "phone": "555-0100",
                         "email": "co@example.com", "website": "https://example.com",
                         "address_full": "1 Main St", "tax_id": "00-0000000", "pay_to": PAY_TO}
    config["inventory"] = {"costing_method": "fifo", "unit_cost_default": "last_cost",
                           "unit_cost_precision": 5}
    s.config = config
    s.prefs = {"currency": {"symbol": "$", "code": "USD", "unit_price_precision": 2},
               "inventory": {"do_serial_nums": True},
               "commissions": {"rate": 0.1}, "fiscal": {"year_start": "01-01"},
               "document_text": {"invoice_comment": "Thank you"}}
    s.save()
    return s


def _user(email, *, staff=False, role=None):
    u = get_user_model().objects.create_user(email=email, password=None,
                                             name_first="T", name_last="U", username=email)
    u.role = role or ("accounting" if staff else "")
    u.save()
    return u


def _get(user, **params):
    client = APIClient()
    client.force_authenticate(user=user)
    resp = client.get("/wcapi/_bootstrap/", params)
    return resp


def _payload(resp):
    assert resp.status_code == 200, resp.content
    body = resp.json()
    while isinstance(body, dict) and "_version" not in body and "data" in body:
        body = body["data"]
    return body


@pytest.mark.django_db
def test_staff_gets_costing_and_phone(company_profile):
    p = _payload(_get(_user("staff@example.com", staff=True)))
    assert p["costing"] == {"unit_cost_default": "last_cost"}
    assert p["company"]["phone"] == "555-0100"
    assert p["inventory"] == {"do_serial_nums": True}
    assert "tax_id" not in p["company"]
    assert "commissions" not in p and "fiscal" not in p


@pytest.mark.django_db
def test_customer_gets_only_portal_paths(company_profile):
    p = _payload(_get(_user("cust@example.com", role="customer")))
    assert p["currency"]["code"] == "USD"
    assert p["company"] == {"name": "Test Co", "website": "https://example.com", "phone": "555-0100",
                            "email": "co@example.com", "pay_to": PAY_TO}
    assert "tax_id" not in p["company"] and "legal_name" not in p["company"]
    assert "costing" not in p and "commissions" not in p and "inventory" not in p
    assert p["document_text"] == {"invoice_comment": "Thank you"}


@pytest.mark.django_db
def test_a_buyer_is_published_what_a_customer_is(company_profile):
    """The key comes from the login's role (Bill, 2026-09-29): a buyer is a customer here."""
    p = _payload(_get(_user("buyer@example.com", role="buyer")))
    assert p["company"]["pay_to"] == PAY_TO


@pytest.mark.django_db
def test_unlisted_role_gets_nothing(company_profile):
    p = _payload(_get(_user("guest@example.com", role="assignee")))
    assert set(p) == {"_version"}


@pytest.mark.django_db
def test_the_staff_tick_box_names_no_key(company_profile):
    """What a person may do comes from their role alone (Q572, S2-012)."""
    u = _user("ticked@example.com", role="customer")
    u.is_staff = True
    u.save()
    p = _payload(_get(u))
    assert "costing" not in p and p["company"]["pay_to"] == PAY_TO


@pytest.mark.django_db
def test_no_roles_gets_nothing(company_profile):
    p = _payload(_get(_user("none@example.com")))
    assert set(p) == {"_version"}


@pytest.mark.django_db
def test_refs_cannot_claim_a_key(company_profile):
    """contact.refs.roles names no key any more; only the role does."""
    u = _user("fake@example.com")
    u.refs = {"roles": ["staff", "user_customer"]}
    u.save()
    p = _payload(_get(u))
    assert set(p) == {"_version"}


@pytest.mark.django_db
def test_version_differs_by_role_and_304_per_role(company_profile):
    staff = _user("staff2@example.com", staff=True)
    cust = _user("cust2@example.com", role="customer")
    v_staff = _payload(_get(staff))["_version"]
    v_cust = _payload(_get(cust))["_version"]
    assert v_staff != v_cust
    assert _get(staff, v=v_staff).status_code == 304
    assert _get(cust, v=v_staff).status_code == 200


@pytest.mark.django_db
def test_missing_exposure_section_fails_closed(company_profile):
    s = company_profile
    config = dict(s.config)
    config.pop("bootstrap_exposure")
    s.config = config
    s.save()
    p = _payload(_get(_user("staff3@example.com", staff=True)))
    assert set(p) == {"_version"}
