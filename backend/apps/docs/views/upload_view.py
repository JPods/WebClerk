from __future__ import annotations

import base64
import logging
import hashlib
import mimetypes
import os
import time
import zlib
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from apps.docs.models import Document
from common.models import default_document_metadata

logger = logging.getLogger(__name__)


def _uploads_root() -> str:
    data_dir = getattr(settings, "DATA_DIR", None)
    base = str(data_dir) if data_dir else os.path.join(os.getcwd(), "data")
    root = os.path.join(base, "uploads", "document")
    os.makedirs(root, exist_ok=True)
    return root


def _safe_filename(name: str) -> str:
    name = os.path.basename(name or "")
    if not name:
        return "upload"
    return name.replace("..", "").replace("/", "").replace("\\", "")


def _compute_checksum(file_obj) -> str:
    hasher = hashlib.sha256()
    for chunk in file_obj.chunks():
        hasher.update(chunk)
    return hasher.hexdigest()


def _encode_inline_content(file_obj) -> Dict[str, Any]:
    file_obj.seek(0)
    raw_bytes = file_obj.read()
    compressed = zlib.compress(raw_bytes, level=9)
    encoded = base64.b64encode(compressed).decode("ascii")
    return {
        "inline_encoding": "zlib+base64",
        "inline_content_b64": encoded,
        "inline_size_bytes": len(raw_bytes),
    }


def _decode_inline_content(doc: Document) -> bytes | None:
    data = doc.config if isinstance(doc.config, dict) else {}
    encoded = data.get("inline_content_b64")
    encoding = data.get("inline_encoding")
    if not isinstance(encoded, str) or not encoded:
        return None
    try:
        compressed = base64.b64decode(encoded.encode("ascii"))
        if encoding == "zlib+base64":
            # Bounded: a small record must not inflate into the server's memory. What passes the
            # limit is unreadable, so its stamp fails and it is held (D3-19).
            from apps.docs.services.athena_review import MAX_INFLATED
            inflater = zlib.decompressobj()
            content = inflater.decompress(compressed, MAX_INFLATED)
            if not inflater.eof:
                logger.warning("document %s: inline content is cut short or inflates past %s bytes; not read",
                               doc.pk, MAX_INFLATED)
                return None
            return content
        return compressed
    except Exception:
        return None


def _build_storage_path(filename: str) -> Dict[str, str]:
    now = datetime.utcnow()
    y = now.strftime("%Y")
    m = now.strftime("%m")
    ext = os.path.splitext(filename)[1]
    key = f"uploads/document/{y}/{m}/{uuid.uuid4().hex}{ext}"
    return {"key": key, "storage": "local"}


def _quarantine_path(filename: str) -> Dict[str, str]:
    """Where an upload waits until it is checked (document_sanitizer.release moves it)."""
    ext = os.path.splitext(filename)[1]
    return {"key": f"quarantine/document/{uuid.uuid4().hex}{ext}", "storage": "quarantine"}


# Types a browser may show in place, under their own type. Everything else is handed over as a
# download of plain bytes (application/octet-stream), so a stored page or script can never run with
# this site's authority. SVG is not here: it is a page that can carry script (S1-006).
INLINE_TYPES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/gif", "image/webp",
                          "application/pdf"})


def document_file(doc) -> Optional[str]:
    """The file on disk for a document: its key under DATA_DIR, never a stored absolute path
    (one source of truth — the data folder can move, the key cannot go stale)."""
    path = (doc.path or {}) if isinstance(doc.path, dict) else {}
    key = path.get("key")
    if not key:
        return None
    root = os.path.realpath(str(settings.DATA_DIR))
    full = os.path.realpath(os.path.join(root, key))
    return full if full.startswith(root + os.sep) else None


def quarantined_file(doc) -> Optional[str]:
    """The held file of a document in quarantine: its real path, links followed, inside the quarantine
    folder; None for any other, a sub-folder included."""
    full = document_file(doc)
    root = os.path.realpath(os.path.join(str(settings.DATA_DIR), "quarantine"))
    return full if full and full.startswith(root + os.sep) and os.path.isfile(full) else None


def stored_content(doc) -> tuple[Optional[str], Optional[bytes]]:
    """What the document holds, as (file on disk, None) or (None, inline bytes); (None, None) when
    neither. The file comes first. Athena's stamp hashes this and the download serves this, so the
    bytes she cleared are the bytes that go out (L7c-017: the two chose in opposite orders)."""
    path = document_file(doc)
    if path and os.path.exists(path):
        return path, None
    return None, _decode_inline_content(doc)


def servable_file(doc) -> Optional[str]:
    """The file the download may serve: under the uploads/document root only (2026-11-29). Never the
    rest of DATA_DIR (backups, exports, snapshots) and never the quarantine folder; a path outside
    WebClerk's storage is a link to someone else's file and is not served."""
    full = document_file(doc)
    if not full:
        return None
    root = os.path.realpath(_uploads_root())
    return full if full.startswith(root + os.sep) else None


def _serialize_document(doc: Document) -> Dict[str, Any]:
    return {
        "id": doc.id,
        "uuid": str(doc.uuid) if getattr(doc, "uuid", None) else None,
        "name": doc.name,
        "slug": doc.slug,
        "status": doc.status,
        "description": doc.description,
        "mime_type": doc.mime_type,
        "size_bytes": doc.size_bytes,
        "path": doc.path,
        "checksum": doc.checksum,
        "target_model": doc.target_model or "",
        "dt_created": doc.dt_created,
    }


class DocumentUploadView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = (MultiPartParser, FormParser)

    def post(self, request):
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "file required"}, status=status.HTTP_400_BAD_REQUEST)

        target_model = request.data.get("target_model") or ""
        parent_id = request.data.get("parent_id")
        purpose = request.data.get("purpose") or "attachment"
        description = request.data.get("description") or ""

        filename = _safe_filename(upload.name)
        mime_type = upload.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"

        # Who may attach to which record, and how much (Bill, 2026-11-29; upload_policy.py).
        from apps.core.services.door import Actor, Refused
        from apps.core.services.record_serialize import visible_queryset
        from apps.core.services.save import save_record
        from apps.docs.services import upload_policy
        actor = Actor.from_request(request)
        refusal = (upload_policy.parent_refusal(actor, target_model, parent_id)
                   or upload_policy.portal_refusal(actor, upload, mime_type, target_model, parent_id))
        if refusal is not None:
            return Response({"detail": refusal.message, "code": refusal.code}, status=refusal.status)

        checksum = _compute_checksum(upload)
        # The same bytes already stored: reuse that document only if this login may see it.
        # Matching any document handed back another owner's id, name and url.
        _model, visible = visible_queryset('document', actor=actor)
        existing = visible.filter(checksum=checksum).first()
        if existing:
            existing_path = existing.path if isinstance(existing.path, dict) else {}
            existing_url = existing_path.get("url") if isinstance(existing_path, dict) else None
            if not isinstance(existing_url, str) or not existing_url:
                existing_url = f"/wcapi/document/{existing.id}/"
            payload = {
                "document_id": existing.id,
                "path": existing_path.get("key") if isinstance(existing_path, dict) else None,
                "checksum": existing.checksum,
                "is_duplicate": True,
                "url": existing_url,
                "name": existing.name,
                "size_bytes": existing.size_bytes,
                "mime_type": existing.mime_type,
                "document": _serialize_document(existing),
            }
            return Response(payload, status=status.HTTP_200_OK)

        # Every upload lands in quarantine; the checks below decide whether it leaves.
        storage = _quarantine_path(filename)
        file_path = os.path.join(str(settings.DATA_DIR), storage["key"])
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        upload.seek(0)
        with open(file_path, "wb") as f:
            for chunk in upload.chunks():
                f.write(chunk)

        metadata = default_document_metadata()
        now_ms = int(timezone.now().timestamp() * 1000)
        metadata.setdefault("history", {})
        metadata["history"]["created"] = {"dt": now_ms, "contact_id": 0}
        metadata["history"]["modified"] = {"dt": now_ms, "contact_id": 0}
        metadata["original_name"] = filename
        metadata["purpose"] = purpose

        if any(k.startswith("address_") for k in request.data.keys()):
            addr = metadata.get("address", {})
            addr["street"] = request.data.get("address_street", addr.get("street"))
            addr["street2"] = request.data.get("address_street2", addr.get("street2"))
            addr["city"] = request.data.get("address_city", addr.get("city"))
            addr["state"] = request.data.get("address_state", addr.get("state"))
            addr["postal_code"] = request.data.get("address_postal_code", addr.get("postal_code"))
            addr["country"] = request.data.get("address_country", addr.get("country"))
            addr["source"] = "manual"
            metadata["address"] = addr

        if request.data.get("geo_lat") and request.data.get("geo_lng"):
            try:
                addr = metadata.get("address", {})
                addr_geo = addr.get("geo", {})
                addr_geo["lat"] = float(request.data.get("geo_lat"))
                addr_geo["lng"] = float(request.data.get("geo_lng"))
                if request.data.get("geo_accuracy"):
                    addr_geo["accuracy"] = float(request.data.get("geo_accuracy"))
                addr["geo"] = addr_geo
                addr["source"] = "browser"
                addr["captured_at"] = now_ms
                metadata["address"] = addr
            except Exception:
                pass

        config_data = {}

        # Quarantine: every new upload starts in quarantine
        from apps.docs.services.document_sanitizer import (
            default_quarantine, sanitize_document,
        )
        # Who sent it, kept with the review facts (server-kept): the attack rules count refusals
        # per login (2026-11-29; metadata.history.created is 0 here, the upload is not a door save).
        config_data["quarantine"] = {**default_quarantine(), "uploaded_by": getattr(request.user, "pk", None)}

        # Stamped before it is a row, then written through the door as the server: the policy above has
        # judged the login, and what the server keeps (path, quarantine, upload) no role may send.
        draft = Document(
            name=filename,
            description=description,
            mime_type=mime_type,
            size_bytes=upload.size,
            path={"storage": "quarantine", "key": storage["key"], "url": ""},
            checksum=checksum,
            purpose=purpose,
            target_model=target_model,
            record_id=int(parent_id) if parent_id else None,
            config=config_data,
            metadata=metadata,
        )

        upload_policy.stamp_upload(draft, actor)
        server = Actor.system(source='upload')
        written = ('name', 'description', 'mime_type', 'size_bytes', 'path', 'checksum', 'purpose', 'target_model',
                   'record_id', 'config', 'metadata', 'refs', 'confidential', 'security_level')
        try:
            with transaction.atomic():
                doc = save_record(server, {f: getattr(draft, f) for f in written}, model_key='document').obj
                url = f"/wcapi/document/{doc.id}/"
                doc = save_record(server, {'path': {**doc.path, 'url': url}}, model_key='document', record_id=doc.pk).obj
        except Refused as refused:          # a name too long, a purpose not listed: no row, so no file either
            os.remove(file_path)
            return Response({"detail": refused.message, "code": refused.code, "details": refused.details},
                            status=refused.status)

        quarantine = sanitize_document(doc, file_path=file_path)
        storage = {"key": doc.path["key"], "storage": doc.path["storage"]}

        geo_data = (metadata.get("address", {}).get("geo", {})) if metadata else {}
        payload = {
            "document_id": doc.id,
            "path": storage["key"],
            "checksum": doc.checksum,
            "is_duplicate": False,
            "url": url,
            "name": doc.name,
            "size_bytes": doc.size_bytes,
            "mime_type": doc.mime_type,
            "purpose": purpose,
            "description": description,
            "has_geo": bool(geo_data.get("lat")),
            "geo_lat": geo_data.get("lat"),
            "geo_lng": geo_data.get("lng"),
            "quarantine": quarantine,
            "document": _serialize_document(doc),
        }
        # The uploader is told it worked, and when it can be opened (Bill, 2026-11-29).
        doc.refresh_from_db()
        from apps.docs.services.document_sanitizer import held_message
        payload.update(review_state=doc.review_state, downloadable=doc.downloadable,
                       message=(f"{doc.name} was received." if doc.downloadable else held_message(doc)))
        return Response(payload, status=status.HTTP_201_CREATED)


def _door_shows(request, document_id: int) -> bool:
    """Whether the door lets this login read the document: a block for its role, and the row
    inside visible_queryset (security level, block, scope)."""
    from apps.core.services import access
    from apps.core.services.door import Actor
    from apps.core.services.record_serialize import visible_queryset
    actor = Actor.from_request(request)
    if actor.is_guarded and access.block_for(actor, 'document') is None:
        return False
    _model, rows = visible_queryset('document', actor=actor)
    return rows.filter(pk=document_id).exists()


DOWNLOAD_LOG = 'document-download'


def log_download(request, doc, ok: bool, code: str = '', reason: str = '', link_id=None) -> None:
    """Every download, served or refused, in the Log with who and when (Bill, 2026-11-29). A served
    one also counts on the document: count_accessed and metadata.history.accessed {dt, contact_id}
    (Document.increment_access, the model's own counter; server-kept). One made through a private
    link names the link (share_view.py); ``doc`` is None when a token matched no link."""
    from apps.core.models.log import Log
    user = getattr(request, 'user', None)
    doc_id = doc.pk if doc else None
    details = {'document_id': doc_id, 'who': getattr(user, 'pk', None), 'when': int(time.time() * 1000)}
    if link_id:
        details['link'] = link_id
    if not ok:
        details.update(code=code, reason=(reason or '')[:500])
    try:
        Log.write(DOWNLOAD_LOG, 'downloaded' if ok else 'refused', user=user, model_name='document',
                  record_id=doc_id, name=((doc.name if doc else '') or '')[:200], details=details)
    except Exception:                                   # the download stands; the miss is reported
        logger.exception('document download log not written: document %s', doc_id)
    if ok:
        doc.increment_access(contact_id=getattr(user, 'pk', 0) or 0)


class FileRefused(Exception):
    """The file is not served: the code and the plain reason, and the status a login is answered."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status_code, code, message


def file_response(doc):
    """The document's file as a response, or FileRefused. Every way out passes here, so a signed-in
    download and a private link meet the same checks: quarantine, then Athena's stamp on the bytes."""
    from apps.docs.services.document_sanitizer import held_message, is_downloadable
    if not is_downloadable(doc):
        if doc.review_state == 'no_file':
            raise FileRefused(status.HTTP_404_NOT_FOUND, 'no_file', held_message(doc))
        raise FileRefused(status.HTTP_403_FORBIDDEN, 'document_held', held_message(doc))
    # Athena's stamp, verified before any byte is served: her signature, and the bytes on disk
    # still the ones she cleared. A stamp that fails sends the document back to her queue.
    if (doc.config or {}).get("quarantine"):
        from apps.docs.services import document_stamp
        ok, code = document_stamp.verify(doc)
        if not ok:
            document_stamp.hold_again(doc, code)
            raise FileRefused(status.HTTP_403_FORBIDDEN, 'stamp_' + code, document_stamp.REASONS.get(code, code))
    mime = (doc.mime_type or "").lower()
    shown = mime in INLINE_TYPES
    content_type = mime if shown else "application/octet-stream"

    path, inline_bytes = stored_content(doc)
    if path and path == servable_file(doc):
        response = FileResponse(open(path, "rb"), as_attachment=not shown,
                                filename=doc.name or None, content_type=content_type)
    elif inline_bytes is not None:
        response = HttpResponse(inline_bytes, content_type=content_type)
        response["Content-Disposition"] = content_disposition_header(not shown, _safe_filename(doc.name))
    else:
        raise FileRefused(status.HTTP_404_NOT_FOUND, 'not_found', 'the file is not in WebClerk storage')
    response["X-Content-Type-Options"] = "nosniff"
    return response


class DocumentDownloadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, document_id: int):
        doc = Document.objects.filter(pk=document_id).first()
        if not doc:
            raise Http404("document not found")

        # The door decides who reads a document, as it does for its record (security audit
        # H4, 2026-11-29): the role's block, then the three read gates. This view's own rule let
        # any login take a level-0 document, compared a parent record's id with a contact's, and
        # read the text field `confidential` as a flag. Not visible is not found.
        if not _door_shows(request, document_id):
            raise Http404("document not found")

        try:
            response = file_response(doc)
        except FileRefused as refused:
            log_download(request, doc, False, refused.code, refused.message)
            if refused.code == 'not_found':
                raise Http404("file not found")
            return Response({"detail": refused.message, "code": refused.code, "review_state": doc.review_state},
                            status=refused.status)
        log_download(request, doc, True)
        return response


class DocumentDeleteView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, document_id: int):
        doc = Document.objects.filter(pk=document_id).first()
        if not doc:
            raise Http404("document not found")

        # The delete door decides who may (visible row, the role's delete right). This view's
        # own rule (the is_staff flag, or an "owner" read from the parent's record_id) refused an
        # admin without the flag, and the door below refused the rest anyway (2026-11-29).

        # The record goes through the delete door; the file goes only once the record is
        # gone for good. Removing the file first (as this did) left a record pointing at
        # nothing whenever the delete then failed — and it always failed, on a
        # hasattr() with one argument (defect B-1, 2026-09-23).
        from django.db import transaction
        from apps.core.services.delete import delete_record
        from apps.core.services.door import Actor, Refused

        full_path = document_file(doc)
        try:
            with transaction.atomic():
                result = delete_record(Actor.from_request(request), 'document', doc.pk)
                if result.deleted and full_path:
                    transaction.on_commit(lambda: _remove_file(full_path))
        except Refused as refused:
            from common.api_responses import api_response
            return api_response(success=False, status_code=refused.status,
                                message=refused.message, error=refused.as_error())
        if not result.deleted:
            raise Http404("document not found")

        return Response({"ok": True, "id": result.obj_id}, status=status.HTTP_200_OK)


def _remove_file(full_path: str) -> None:
    """After the record is committed as deleted, remove the file — only if WebClerk stored it.

    A document can point at a file WebClerk never owned (in wc_demo, 59 of 60 point into
    a SketchUp plugin folder). Deleting the record must not delete the user's own file,
    so anything outside the uploads root is left where it is. A file that will not go
    is logged, not raised: the record is already gone.
    """
    import logging
    log = logging.getLogger('console')
    target = os.path.realpath(full_path)
    roots = [os.path.realpath(_uploads_root()),
             os.path.realpath(os.path.join(str(settings.DATA_DIR), "quarantine", "document"))]
    if not any(os.path.commonpath([root, target]) == root for root in roots):
        log.info("[DOCS] Deleted document pointed outside uploads; file left: %s", full_path)
        return
    try:
        if os.path.exists(target):
            os.remove(target)
    except OSError as e:
        log.warning("[DOCS] Deleted document's file not removed %s: %s", full_path, e)
