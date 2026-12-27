"""SecretGuardMiddleware: a password in any JSON write is refused with a 422 before a view runs."""
import json
import random
import string

from django.http import HttpResponse
from django.test import RequestFactory

from common.middleware.secret_guard import SecretGuardMiddleware

rf = RequestFactory()
mw = SecretGuardMiddleware(lambda r: HttpResponse("stored"))


def _post(path, body):
    return mw(rf.post(path, data=json.dumps(body), content_type="application/json"))


def test_note_with_password_is_refused():
    r = _post("/wcapi/action/", {"model": "action", "fields": {"comments": {"notes": "router wifi password is Summer2026!"}}})
    assert r.status_code == 422
    body = json.loads(r.content)
    assert body["error"]["code"] == "secret_detected"
    assert "Summer2026" not in r.content.decode()
    assert body["error"]["fields"] == ["fields.comments.notes"]


def test_clean_note_passes():
    assert _post("/wcapi/action/", {"model": "action", "fields": {"name": "Change the WiFi password"}}).content == b"stored"


def test_password_forms_and_login_are_exempt():
    assert _post("/wcapi/token/", {"email": "a@b.test", "password": "Summer2026!"}).content == b"stored"
    assert _post("/wcapi/contact/", {"model": "contact", "fields": {"password": "Summer2026!"}}).content == b"stored"


def test_alice_chat_is_scanned():
    assert _post("/ai/ask/", {"question": "my postgres is postgres://u:Summer2026@db:5432/x"}).status_code == 422


def test_the_wchq_token_door_is_exempt_by_its_exact_path_only():
    body = {"token": "ab12" * 16}
    assert _post("/wcapi/connection/7/athena_token/", body).content == b"stored"
    for path in ("/wcapi/connection/7/athena_token/%0A", "/wcapi/connection/%D9%A7/athena_token/",
                 "/wcapi/connection/7/athena_token", "/wcapi/connection/7/athena_token/x/", "/wcapi/setting/7/athena_token/"):
        assert _post(path, body).status_code == 422, path


def test_the_carrier_keys_door_is_exempt_by_its_exact_path_only():
    body = {"keys": {"client_secret": "ab12" * 16}}
    assert _post("/wcapi/connection/7/keep_keys/", body).content == b"stored"
    for path in ("/wcapi/connection/7/keep_keys/%0A", "/wcapi/connection/7/keep_keys", "/wcapi/connection/7/keep_keys/x/",
                 "/wcapi/connection/7/keys/", "/wcapi/setting/7/keep_keys/"):
        assert _post(path, body).status_code == 422, path


def test_the_card_pay_door_lets_the_card_token_in_by_its_name_and_its_exact_path_only():
    """Bill, 2026-12-27, Q756. The token is shaped as the card form's: 26 letters and digits in both cases,
    made here so that no file holds one."""
    rnd = random.Random(7)
    token = "".join(rnd.choice(string.ascii_letters + string.digits) for _ in range(26))
    body = {"amount": "100.00", "payment_method_token": token}
    assert _post("/wcapi/cash/7/pay/", body).content == b"stored"
    for path in ("/wcapi/cash/7/pay/%0A", "/wcapi/cash/%D9%A7/pay/", "/wcapi/cash/7/pay", "/wcapi/cash/7/pay/x/",
                 "/wcapi/cash/7/", "/wcapi/cash/", "/wcapi/cash/7/refund/", "/wcapi/invoice/7/pay/",
                 "/wcapi/cash/_receive/spreedly/", "/x/wcapi/cash/7/pay/"):
        r = _post(path, body)
        assert r.status_code == 422, path
        assert json.loads(r.content)["error"]["fields"] == ["payment_method_token"] and token not in r.content.decode()
    for more, field in (({"auth_token": token}, "auth_token"), ({"token": token}, "token"),
                        ({"Payment_Method_Token": token}, "Payment_Method_Token"),
                        ({"card": {"payment_method_token": token}}, "card.payment_method_token"),
                        ({"note": "wifi password is Summer2026!"}, "note")):
        r = _post("/wcapi/cash/7/pay/", {**body, **more})
        assert r.status_code == 422 and json.loads(r.content)["error"]["fields"] == [field], more
    # What it holds is still read: another service's key there is refused, and so is anything but one text.
    for held in ("sk-ant-" + token * 2, {"token": token}, [{"api_key": token}]):
        assert _post("/wcapi/cash/7/pay/", {"amount": "1.00", "payment_method_token": held}).status_code == 422, held
