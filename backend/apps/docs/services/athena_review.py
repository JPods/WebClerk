"""Athena's review of an uploaded document: three checks the sanitizer does not make (Bill, 2026-11-29).

Bill ruled out a clearance that is review in name only. The sanitizer (document_sanitizer) already
scans with ClamAV, refuses executables by their first bytes, re-encodes images, strips SVG
scripts, and refuses a PDF whose uncompressed text carries /JS, /JavaScript, /Launch or
/EmbeddedFile. Athena adds what it does not:

1. PDF object streams. The sanitizer's stated limit is that markers inside compressed streams are
   not seen. Athena inflates every FlateDecode stream (zlib, no PDF library) and looks for the same
   markers inside.
2. Office files. A docx, xlsx or pptx that carries macros (a vbaProject part, or a macro-enabled
   content type) is refused, as is the macro-enabled kind by name (.docm, .xlsm, .pptm and the rest).
3. The type against the record. The bytes must be what the upload declared (its MIME type and its
   extension agree with what the file begins as), and where the upload says what it is for, the
   type must fit. Today an upload declares one thing about its use, `purpose`, and the rule that can
   be enforced from it is: a photo or an image is an image. Nothing else is mapped; there is no
   per-parent-model rule, because an upload does not declare one.

Plain code, the same answer every time; each failure is a named reason.
"""
from __future__ import annotations

import io
import os
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import List, Optional

PDF_REFUSED = (b"/JS", b"/JavaScript", b"/Launch", b"/EmbeddedFile")
MAX_INFLATED = 64 * 1024 * 1024          # a stream that inflates past this is refused, not read

OFFICE_TYPES = {
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'pptx',
    'application/vnd.ms-word.document.macroenabled.12': 'docm',
    'application/vnd.ms-excel.sheet.macroenabled.12': 'xlsm',
    'application/vnd.ms-powerpoint.presentation.macroenabled.12': 'pptm',
}
MACRO_EXTENSIONS = ('.docm', '.dotm', '.xlsm', '.xltm', '.xlsb', '.xlam', '.pptm', '.potm', '.ppam', '.ppsm', '.sldm')
OFFICE_EXTENSIONS = ('.docx', '.xlsx', '.pptx') + MACRO_EXTENSIONS

#: What a file begins as, by declared type (the bytes must agree with the declaration).
SIGNATURES = {
    'application/pdf': (b'%PDF-',),
    'image/png': (b'\x89PNG\r\n\x1a\n',),
    'image/jpeg': (b'\xff\xd8\xff',),
    'image/jpg': (b'\xff\xd8\xff',),
    'image/gif': (b'GIF87a', b'GIF89a'),
    'image/webp': (b'RIFF',),
    **{mime: (b'PK\x03\x04',) for mime in OFFICE_TYPES},
}
EXTENSIONS = {
    'application/pdf': ('.pdf',), 'image/png': ('.png',), 'image/jpeg': ('.jpg', '.jpeg'),
    'image/jpg': ('.jpg', '.jpeg'), 'image/gif': ('.gif',), 'image/webp': ('.webp',),
    **{mime: (f'.{ext}',) for mime, ext in OFFICE_TYPES.items()},
}
#: The one use an upload declares (its purpose) that implies a type today.
IMAGE_PURPOSES = ('photo', 'image', 'picture')


@dataclass
class Review:
    ok: bool
    reasons: List[str] = field(default_factory=list)
    checks: List[str] = field(default_factory=list)


def _read(path: str) -> bytes:
    with open(path, 'rb') as f:
        return f.read()


def check_pdf_streams(content: bytes) -> List[str]:
    """Inflate every FlateDecode stream and look for the markers the sanitizer refuses."""
    reasons = []
    for match in re.finditer(rb'stream\r?\n', content):
        start = match.end()
        end = content.find(b'endstream', start)
        if end < 0:
            break
        dictionary = content[max(0, match.start() - 512):match.start()]
        if b'FlateDecode' not in dictionary:
            continue
        try:
            inflater = zlib.decompressobj()
            inflated = inflater.decompress(content[start:end], MAX_INFLATED)
            if inflater.unconsumed_tail:
                reasons.append('a compressed PDF stream inflates past 64 MB and is not read')
                continue
        except zlib.error:
            continue                                  # not deflate after all: the sanitizer saw it raw
        found = [m.decode() for m in PDF_REFUSED if re.search(re.escape(m) + rb'(?![A-Za-z])', inflated)]
        if found:
            reasons.append(f"the PDF hides active content in a compressed stream: {', '.join(sorted(set(found)))}")
    return reasons


def check_office(content: bytes, name: str) -> List[str]:
    """Refuse macros: a vbaProject part, a macro-enabled content type, or the macro-enabled kind."""
    reasons = []
    lowered = (name or '').lower()
    if lowered.endswith(MACRO_EXTENSIONS):
        reasons.append(f'the file is a macro-enabled Office file ({os.path.splitext(lowered)[1]})')
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            names = [n.lower() for n in z.namelist()]
            if any(n.endswith('vbaproject.bin') for n in names):
                reasons.append('the Office file carries macros (vbaProject)')
            if '[content_types].xml' in names:
                types = z.read('[Content_Types].xml').lower()
                if b'macroenabled' in types or b'vbaproject' in types:
                    reasons.append('the Office file declares macro-enabled content')
    except zipfile.BadZipFile:
        reasons.append('the file says it is an Office document but is not one')
    return sorted(set(reasons))


def check_type(content: bytes, mime: str, name: str, purpose: str) -> List[str]:
    """The bytes are what the upload declared, the extension agrees, and the purpose fits."""
    reasons = []
    mime = (mime or '').lower()
    signatures = SIGNATURES.get(mime)
    if signatures and not content.startswith(signatures):
        reasons.append(f'the file says {mime} but its bytes are not that')
    extensions = EXTENSIONS.get(mime)
    ext = os.path.splitext((name or '').lower())[1]
    if extensions and ext and ext not in extensions:
        reasons.append(f'the file is named {ext} but says {mime}')
    if (purpose or '').lower() in IMAGE_PURPOSES and not mime.startswith('image/'):
        reasons.append(f'it was sent as a {purpose} but is not an image ({mime or "no type"})')
    return reasons


def review(doc, file_path: Optional[str] = None) -> Review:
    """Run Athena's three checks on a document's stored file. Not readable is not a pass."""
    from apps.docs.views.upload_view import _decode_inline_content, document_file
    content = None
    path = file_path or document_file(doc)
    if path and os.path.exists(path):
        content = _read(path)
    if content is None:
        content = _decode_inline_content(doc)
    if content is None:
        return Review(False, ['the file could not be read, so it was not reviewed'], [])
    mime = (doc.mime_type or '').lower()
    name = doc.name or ''
    purpose = (doc.metadata or {}).get('purpose') if isinstance(doc.metadata, dict) else ''
    reasons, checks = [], ['type']
    from apps.docs.services.athena_network import KNOWN_BAD_REASON, known_bad
    bad = known_bad()
    if bad:
        import hashlib
        checks.append('athena_network')
        if hashlib.sha256(content).hexdigest() in bad:
            reasons.append(KNOWN_BAD_REASON)
    reasons += check_type(content, mime, name, purpose or getattr(doc, 'purpose', '') or '')
    if mime == 'application/pdf' or content.startswith(b'%PDF-'):
        checks.append('pdf_streams')
        reasons += check_pdf_streams(content)
    if mime in OFFICE_TYPES or name.lower().endswith(OFFICE_EXTENSIONS):
        checks.append('office_macros')
        reasons += check_office(content, name)
    return Review(not reasons, reasons, checks)
