"""Athena's three checks, beyond the sanitizer's (Bill, 2026-11-29: no review in name only)."""
import io
import zipfile
import zlib

import pytest

from apps.docs.services import athena_review as ar
from apps.docs.services.document_sanitizer import CheckFailed, check_pdf


def _pdf(body: bytes, compress: bool) -> bytes:
    stream = zlib.compress(body) if compress else body
    flate = b'/Filter /FlateDecode ' if compress else b''
    return (b'%PDF-1.4\n1 0 obj << /Type /ObjStm ' + flate + b'/Length ' + str(len(stream)).encode()
            + b' >>\nstream\n' + stream + b'\nendstream\nendobj\n%%EOF\n')


# ── 1. PDF object streams ────────────────────────────────────────────────

def test_the_sanitizer_misses_javascript_inside_a_compressed_stream_and_athena_finds_it():
    pdf = _pdf(b'<< /S /JavaScript /JS (app.alert(1)) >>', compress=True)
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.pdf') as f:
        f.write(pdf)
        f.flush()
        check_pdf(f.name)                                  # the stated gap: the sanitizer passes it
    reasons = ar.check_pdf_streams(pdf)
    assert reasons and 'compressed stream' in reasons[0] and '/JavaScript' in reasons[0]


@pytest.mark.parametrize('marker', [b'/Launch', b'/EmbeddedFile'])
def test_other_refused_markers_in_a_stream(marker):
    assert ar.check_pdf_streams(_pdf(b'<< /S ' + marker + b' >>', compress=True))


def test_a_clean_compressed_pdf_passes():
    assert ar.check_pdf_streams(_pdf(b'BT /F1 12 Tf (Invoice 1001) Tj ET', compress=True)) == []


# ── 2. Office macros ─────────────────────────────────────────────────────

def _office(parts: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return out.getvalue()


CLEAN_TYPES = b'<Types><Override ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'


def test_a_docx_without_macros_passes():
    assert ar.check_office(_office({'[Content_Types].xml': CLEAN_TYPES, 'word/document.xml': b'<w/>'}),
                           'letter.docx') == []


def test_a_vba_project_is_refused_whatever_the_name():
    reasons = ar.check_office(_office({'[Content_Types].xml': CLEAN_TYPES, 'word/vbaProject.bin': b'x'}),
                              'letter.docx')
    assert any('vbaProject' in r for r in reasons)


def test_a_macro_enabled_type_is_refused():
    types = b'<Types><Override ContentType="application/vnd.ms-word.document.macroEnabled.main+xml"/></Types>'
    assert ar.check_office(_office({'[Content_Types].xml': types}), 'x.docx')
    assert ar.check_office(_office({'[Content_Types].xml': CLEAN_TYPES}), 'budget.xlsm')


def test_a_fake_office_file_is_refused():
    assert ar.check_office(b'not a zip', 'x.docx') == ['the file says it is an Office document but is not one']


# ── 3. type against the record ───────────────────────────────────────────

PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 20


def test_bytes_must_be_what_the_upload_declared():
    assert ar.check_type(PNG, 'application/pdf', 'x.pdf', 'attachment') == [
        'the file says application/pdf but its bytes are not that']
    assert ar.check_type(PNG, 'image/png', 'x.png', 'attachment') == []


def test_the_extension_must_agree():
    assert ar.check_type(PNG, 'image/png', 'x.exe', 'attachment') == ['the file is named .exe but says image/png']


def test_a_photo_is_an_image():
    pdf = _pdf(b'ok', compress=False)
    assert ar.check_type(pdf, 'application/pdf', 'x.pdf', 'photo') == [
        'it was sent as a photo but is not an image (application/pdf)']
    assert ar.check_type(PNG, 'image/png', 'x.png', 'photo') == []


@pytest.mark.django_db
def test_review_runs_the_checks_that_apply_and_names_each_reason(tmp_path):
    from apps.docs.models import Document
    path = tmp_path / 'bad.pdf'
    path.write_bytes(_pdf(b'<< /JS (x) >>', compress=True))
    doc = Document.objects.create(name='bad.pdf', mime_type='application/pdf', metadata={'purpose': 'attachment'})
    result = ar.review(doc, file_path=str(path))
    assert not result.ok and result.checks == ['type', 'pdf_streams']
    assert any('/JS' in r for r in result.reasons)


@pytest.mark.django_db
def test_a_file_that_cannot_be_read_is_not_a_pass():
    from apps.docs.models import Document
    doc = Document.objects.create(name='gone.pdf', mime_type='application/pdf', path={'key': 'nowhere/gone.pdf'})
    result = ar.review(doc)
    assert not result.ok and 'could not be read' in result.reasons[0]
