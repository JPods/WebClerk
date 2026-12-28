"""An upload waits in a quarantine folder until a check that applies to it has run and
passed; only then is it moved to permanent storage (Bill, 2026-11-22)."""
import io
import os
from unittest import mock

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.docs.models import Document
from apps.docs.services import document_sanitizer as san

PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog /OpenAction 2 0 R >> endobj\n%%EOF\n"


def _png() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def box(tmp_path, settings):
    """A private data folder and a signed-in person; the scanner's answer is set per test.
    An admin: the door decides who downloads (audit H4), and these tests are about quarantine."""
    settings.DATA_DIR = tmp_path
    settings.ATHENA_WC_EMAIL = ATHENA
    from django.contrib.auth import get_user_model
    user = get_user_model().objects.create_user(
        email="q@test.example", password="x", name_first="Q", name_last="T", username="",
        role="admin")
    client = APIClient()
    client.force_authenticate(user)
    state = {"scan": ("clean", [])}
    with mock.patch.object(san, "clamav_scan", side_effect=lambda path: state["scan"]):
        yield client, state, tmp_path


ATHENA = "athena@quarantine-test.internal"


def _cleared_by_athena(doc):
    """Every document is cleared through Athena (Bill, 2026-11-29): her pass, as her login."""
    from apps.core.models import Contact
    from apps.docs.services import athena_pass
    Contact.objects.get_or_create(email=ATHENA, defaults={"role": "agent", 'config': {'agent': {'key': 'athena'}}})
    athena_pass.run()
    doc.refresh_from_db()
    return doc


def _upload(client, name, content, mime):
    r = client.post("/wcapi/upload/", {"file": SimpleUploadedFile(name, content, content_type=mime)},
                    format="multipart")
    assert r.status_code == 201, r.content
    body = r.json()
    return Document.objects.get(pk=body.get("data", body)["document_id"])


def _files(root, folder):
    return [f for _, _, names in os.walk(root / folder) for f in names]


@pytest.mark.django_db
def test_a_clean_file_is_checked_then_moved_to_permanent_storage(box):
    client, state, root = box
    doc = _upload(client, "terms.pdf", PDF, "application/pdf")
    assert doc.config["quarantine"]["status"] == "sanitized" and doc.path["storage"] == "quarantine"
    assert client.get(f"/wcapi/document/{doc.id}/download/").status_code == 403
    doc = _cleared_by_athena(doc)
    q = doc.config["quarantine"]
    assert (q["status"], q["sanitized"], q["virus_scan"]) == ("cleared", True, "clean")
    assert q["released_at"] and "PDF has /OpenAction (allowed)" in q["threats_found"]
    assert doc.path["storage"] == "local" and doc.path["key"].startswith("uploads/document/")
    assert _files(root, "quarantine") == [] and len(_files(root, "uploads")) == 1
    assert doc.metadata["virus"]["status"] == "clean" and doc.metadata["virus"]["quarantined"] is False
    r = client.get(f"/wcapi/document/{doc.id}/download/")
    assert r.status_code == 200 and r["X-Content-Type-Options"] == "nosniff"


@pytest.mark.django_db
def test_no_scanner_is_not_a_pass(box):
    client, state, root = box
    state["scan"] = ("not_run", ["virus scanner not reachable"])
    doc = _upload(client, "prices.csv", b"sku,price\nA,1\n", "text/csv")
    q = doc.config["quarantine"]
    assert (q["status"], q["sanitized"], q["virus_scan"]) == ("pending", False, "not_run")
    assert "waiting for a virus scan" in q["reason"]
    assert doc.path["storage"] == "quarantine" and len(_files(root, "quarantine")) == 1
    assert _files(root, "uploads") == []
    r = client.get(f"/wcapi/document/{doc.id}/download/")
    assert r.status_code == 403 and "waiting for a virus scan" in str(r.json())

    # the scanner comes up; the recheck passes it to Athena, whose pass releases it
    state["scan"] = ("clean", [])
    call_command("quarantine", "--recheck")
    doc.refresh_from_db()
    assert doc.config["quarantine"]["status"] == "sanitized"
    doc = _cleared_by_athena(doc)
    assert doc.config["quarantine"]["status"] == "cleared" and doc.path["storage"] == "local"
    assert _files(root, "quarantine") == []
    assert client.get(f"/wcapi/document/{doc.id}/download/").status_code == 200


@pytest.mark.django_db
def test_an_image_is_made_safe_by_its_own_check_without_a_scanner(box):
    client, state, root = box
    state["scan"] = ("not_run", ["virus scanner not reachable"])
    doc = _upload(client, "photo.png", _png() + b"<script>hidden</script>", "image/png")
    assert doc.config["quarantine"]["status"] == "sanitized"      # made safe; waits for Athena
    stored = (root / doc.path["key"]).read_bytes()
    assert b"hidden" not in stored and stored.startswith(b"\x89PNG")
    assert doc.metadata["virus"]["status"] == "skipped"


@pytest.mark.django_db
@pytest.mark.parametrize("name, content, mime, reason", [
    ("photo.png", b"<html><script>alert(1)</script></html>", "image/png", "not a readable PNG image"),
    ("photo.jpg", _png(), "image/jpeg", "says image/jpeg but holds PNG"),
    ("form.pdf", b"%PDF-1.4\n<< /S /JavaScript /JS (app.alert(1)) >>\n", "application/pdf", "active content: /JS, /JavaScript"),
    ("invoice.pdf", b"<html>not a pdf</html>", "application/pdf", "does not begin as one"),
    ("report.pdf", b"MZ\x90\x00 this is a program", "application/pdf", "Windows executable"),
    ("notes.txt", b"#!/bin/sh\nrm -rf ~\n", "text/plain", "script with an interpreter line"),
])
def test_what_is_refused_stays_in_quarantine(box, name, content, mime, reason):
    client, state, root = box
    doc = _upload(client, name, content, mime)
    q = doc.config["quarantine"]
    assert (q["status"], q["sanitized"]) == ("failed", False) and reason in q["reason"]
    assert doc.path["storage"] == "quarantine" and _files(root, "uploads") == []
    assert client.get(f"/wcapi/document/{doc.id}/download/").status_code == 403


@pytest.mark.django_db
def test_an_infected_file_is_refused_whatever_its_type(box):
    client, state, root = box
    state["scan"] = ("infected", ["Eicar-Test-Signature (FOUND)"])
    doc = _upload(client, "photo.png", _png(), "image/png")
    assert doc.config["quarantine"]["status"] == "failed"
    assert doc.metadata["virus"]["status"] == "infected"
    assert doc.metadata["virus"]["threat"] == "Eicar-Test-Signature (FOUND)"
    assert doc.path["storage"] == "quarantine"


@pytest.mark.django_db
def test_every_file_waits_for_athena(box):
    client, state, root = box
    doc = _upload(client, "terms.pdf", PDF, "application/pdf")
    assert doc.config["quarantine"]["status"] == "sanitized"
    assert doc.path["storage"] == "quarantine"
    assert client.get(f"/wcapi/document/{doc.id}/download/").status_code == 403
    doc = _cleared_by_athena(doc)
    assert doc.config["quarantine"]["status"] == "cleared" and doc.path["storage"] == "local"
    assert _files(root, "quarantine") == []
    assert client.get(f"/wcapi/document/{doc.id}/download/").status_code == 200


@pytest.mark.django_db
def test_a_page_is_handed_over_as_a_download_never_shown_in_place(box):
    client, state, root = box
    doc = _cleared_by_athena(_upload(client, "page.html", b"<html><script>alert(1)</script></html>", "text/html"))
    r = client.get(f"/wcapi/document/{doc.id}/download/")
    assert r.status_code == 200
    assert r["Content-Disposition"].startswith("attachment")
    assert r["X-Content-Type-Options"] == "nosniff"
    picture = _cleared_by_athena(_upload(client, "photo.png", _png(), "image/png"))
    assert client.get(f"/wcapi/document/{picture.id}/download/")["Content-Disposition"].startswith("inline")


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><title>marker</title><rect/></svg>'


@pytest.mark.django_db
def test_an_svg_is_handed_over_as_plain_bytes_never_shown_in_place(box):
    """S1-006: an SVG is a page that can carry script; it is stored as sent and only downloaded."""
    client, state, root = box
    doc = _cleared_by_athena(_upload(client, "logo.svg", SVG, "image/svg+xml"))
    r = client.get(f"/wcapi/document/{doc.id}/download/")
    assert r.status_code == 200 and b"".join(r.streaming_content) == SVG
    assert r["Content-Disposition"].startswith("attachment")
    assert r["Content-Type"] == "application/octet-stream" and r["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'none'" in r["Content-Security-Policy"]


@pytest.mark.django_db
def test_an_svg_waits_for_the_virus_scan_like_any_other_file(box):
    client, state, root = box
    state["scan"] = ("not_run", ["virus scanner not reachable"])
    q = _upload(client, "logo.svg", SVG, "image/svg+xml").config["quarantine"]
    assert (q["status"], q["sanitized"]) == ("pending", False)


@pytest.mark.django_db
def test_a_type_changed_after_clearance_is_never_served_as_that_type(box):
    """L7c-016, the serving half: the stored type chooses only among the types shown in place."""
    client, state, root = box
    doc = _cleared_by_athena(_upload(client, "note.txt", b"marker", "text/plain"))
    for mime in ("image/svg+xml", "text/html", "application/xhtml+xml", "text/xml"):
        Document.objects.filter(pk=doc.pk).update(mime_type=mime)
        r = client.get(f"/wcapi/document/{doc.id}/download/")
        assert r["Content-Type"] == "application/octet-stream", mime
        assert r["Content-Disposition"].startswith("attachment"), mime


@pytest.mark.django_db
def test_the_bytes_athena_stamped_are_the_bytes_served(box):
    """L7c-017: inline content added to a cleared document that has a file is not what goes out."""
    import base64
    client, state, root = box
    doc = _cleared_by_athena(_upload(client, "note.txt", b"the file she cleared", "text/plain"))
    doc.config["inline_content_b64"] = base64.b64encode(b"added later").decode()
    Document.objects.filter(pk=doc.pk).update(config=doc.config)
    r = client.get(f"/wcapi/document/{doc.id}/download/")
    assert r.status_code == 200 and b"".join(r.streaming_content) == b"the file she cleared"


def test_the_file_is_chosen_in_one_place():
    """The review, the stamp and the download all take stored_content's choice."""
    import inspect
    from apps.docs.services import athena_review, document_sanitizer, document_stamp
    from apps.docs.views import upload_view
    for reader in (document_sanitizer.check_stored, athena_review.review, document_stamp.stored_sha256,
                   upload_view.file_response):
        source = inspect.getsource(reader)
        assert 'stored_content(' in source and '_decode_inline_content' not in source, reader.__name__


def test_inline_content_that_inflates_past_the_limit_is_not_read(monkeypatch):
    """D3-19: the size of what comes out is bounded, not only what is stored."""
    import base64
    import zlib
    from apps.docs.services import athena_review
    from apps.docs.views.upload_view import stored_content
    monkeypatch.setattr(athena_review, 'MAX_INFLATED', 100)

    def doc(size):
        packed = base64.b64encode(zlib.compress(b'x' * size)).decode()
        return Document(config={'inline_content_b64': packed, 'inline_encoding': 'zlib+base64'})
    assert stored_content(doc(100)) == (None, b'x' * 100)
    assert stored_content(doc(101)) == (None, None)


def test_the_scanner_that_is_not_there_says_so(settings):
    settings.CLAMD_SOCKET = "/nonexistent/clamd.sock"
    state, findings = san.clamav_scan(__file__)
    assert state == "not_run" and "not reachable at /nonexistent/clamd.sock" in findings[0]
