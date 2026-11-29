"""Give demo customers real documents, so the portal's Files dialog has something to show (Bill
approved, 2026-11-29: of wc_demo's 1198 documents none sat on a customer's order, invoice or
support request).

    manage.py seed_demo_documents            # report: what it would add
    manage.py seed_demo_documents --apply    # add them
    manage.py seed_demo_documents --remove   # take out what it added (report; --apply to do it)

Demo and training data sets only (DATA_SET_KIND); a live one is refused.

What it adds, all generated, no real company, person or logo:
- for up to six customers with invoices: one invoice's own PDF, made by the report renderer
  (render_report.py: the invoice template with the record's data), on the invoice;
- for two of them: a one-page "signed agreement" PDF on the customer record that says it is a
  demo document;
- for two support requests that carry a customer: a small PNG standing in for a photo of a
  broken item.

Every file goes in the way an upload does: DocumentUploadView (quarantine, check, move), as the
system administrator; then the door publishes it (save_record: confidential public, level 1), and
the Document behaviour stamps the customer from the parent. Nothing is inserted by hand.

Its own documents carry purpose 'demo_seed'. A parent that already has one is skipped, so a
second run adds nothing.
"""
from __future__ import annotations

import io
from typing import List, Tuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

PURPOSE = 'demo_seed'
KINDS = ('demo', 'training')
INVOICE_CUSTOMERS = 6
AGREEMENTS = 2
PHOTOS = 2


class Command(BaseCommand):
    help = "Add generated demo documents to demo customers' records (report unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write.')
        parser.add_argument('--remove', action='store_true', help='Take out what this command added.')

    def handle(self, *args, **options):
        kind = (getattr(settings, 'DATA_SET_KIND', 'live') or 'live').lower()
        if kind not in KINDS:
            raise CommandError(f'seed_demo_documents runs on demo or training data only; this data set '
                               f'is {kind!r} (DATA_SET_KIND).')
        from apps.core.services import system_admin
        admin_entry = system_admin.current()
        if admin_entry is None:
            raise CommandError('No active admin login: the documents are uploaded as the system administrator.')
        from apps.core.models import Contact
        admin = Contact.objects.get(pk=admin_entry['id'])
        apply = options['apply']
        if options['remove']:
            return self._remove(admin, apply)
        plan = self._plan()
        verb = 'Adding' if apply else 'Would add'
        for model, parent, label, _make in plan:
            self.stdout.write(f'{verb} {label} on {model} {getattr(parent, "ida", "") or parent.pk}')
        if not plan:
            self.stdout.write('Nothing to add: every chosen record already has its demo document.')
        if not apply:
            self.stdout.write(f'{len(plan)} document(s). Run with --apply to add them.')
            return
        made = [self._upload(admin, model, parent, label, make) for model, parent, label, make in plan]
        self.stdout.write(f'Added {len([m for m in made if m])} document(s).')

    # ── what to add ──────────────────────────────────────────────────────

    def _seeded(self, model: str, pk: int) -> bool:
        from apps.docs.models import Document
        return Document.objects.filter(purpose=PURPOSE, target_model=model, record_id=pk).exists()

    def _plan(self) -> List[Tuple[str, object, str, object]]:
        from apps.core.models import Action
        from apps.orgs.models import Customer
        from apps.transactions.models import Invoice
        plan = []
        customer_ids = list(Invoice.objects.filter(customer_id__isnull=False).order_by('customer_id')
                            .values_list('customer_id', flat=True).distinct()[:INVOICE_CUSTOMERS])
        for n, cid in enumerate(customer_ids):
            invoice = Invoice.objects.filter(customer_id=cid).order_by('-pk').first()
            if not self._seeded('invoice', invoice.pk):
                plan.append(('invoice', invoice, f'invoice PDF {invoice.ida}', self._invoice_pdf))
            customer = Customer.objects.filter(pk=cid).first()
            if n < AGREEMENTS and customer and not self._seeded('customer', customer.pk):
                plan.append(('customer', customer, 'demo signed agreement', self._agreement_pdf))
        requests = [a for a in Action.objects.filter(refs__links__has_key='customer').order_by('pk')[:500]
                    if ((a.refs or {}).get('links') or {}).get('customer')][:PHOTOS]
        for action in requests:
            if not self._seeded('action', action.pk):
                plan.append(('action', action, 'demo photo of a broken item', self._photo_png))
        return plan

    # ── the generated files ──────────────────────────────────────────────

    def _invoice_pdf(self, invoice) -> Tuple[str, bytes, str]:
        import weasyprint
        from apps.core.services import render_report as rr
        html = rr._template_invoice(rr._load_single_record('invoice', invoice.pk), rr._get_company_info())
        return f'invoice-{invoice.ida or invoice.pk}.pdf', weasyprint.HTML(string=html).write_pdf(), 'application/pdf'

    def _agreement_pdf(self, customer) -> Tuple[str, bytes, str]:
        import weasyprint
        from html import escape
        name = escape(customer.company or f'Customer {customer.pk}')
        html = (f'<html><body style="font-family:sans-serif;margin:1in">'
                f'<h1>Service agreement (demo)</h1><p><strong>This is a demo document</strong>, generated '
                f'for the demonstration data set. It is not an agreement and binds no one.</p>'
                f'<p>Customer: {name}</p><p>Signed: <em>(demo signature)</em></p></body></html>')
        return f'agreement-{customer.pk}.pdf', weasyprint.HTML(string=html).write_pdf(), 'application/pdf'

    def _photo_png(self, action) -> Tuple[str, bytes, str]:
        from PIL import Image, ImageDraw
        image = Image.new('RGB', (320, 200), (220, 224, 230))
        draw = ImageDraw.Draw(image)
        draw.rectangle([40, 50, 280, 150], outline=(90, 90, 100), width=4)
        draw.line([60, 60, 260, 140], fill=(180, 40, 40), width=5)
        draw.text((50, 165), f'demo photo: broken item (request {action.pk})', fill=(40, 40, 40))
        out = io.BytesIO()
        image.save(out, format='PNG')
        return f'broken-item-{action.pk}.png', out.getvalue(), 'image/png'

    # ── in through the doors ─────────────────────────────────────────────

    def _upload(self, admin, model, parent, label, make):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from rest_framework.test import APIRequestFactory, force_authenticate
        from apps.core.services.door import Actor
        from apps.core.services.save import save_record
        from apps.docs.models import Document
        from apps.docs.views.upload_view import DocumentUploadView
        name, content, mime = make(parent)
        request = APIRequestFactory().post('/wcapi/upload/', {
            'file': SimpleUploadedFile(name, content, content_type=mime), 'target_model': model,
            'parent_id': parent.pk, 'purpose': PURPOSE, 'description': f'Demo document: {label}'},
            format='multipart')
        force_authenticate(request, user=admin)
        response = DocumentUploadView.as_view()(request)
        body = response.data.get('data', response.data) if hasattr(response, 'data') else {}
        if response.status_code not in (200, 201) or not body.get('document_id'):
            self.stderr.write(f'Not added ({label}): {getattr(response, "data", response.status_code)}')
            return None
        doc = Document.objects.get(pk=body['document_id'])
        save_record(Actor(user=admin, kind='user', source='command'),
                    {'confidential': 'public', 'security_level': 1},
                    model_key='document', record_id=doc.pk, expected_version=doc.version)
        return doc.pk

    def _remove(self, admin, apply: bool):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from apps.docs.models import Document
        from apps.docs.views.upload_view import DocumentDeleteView
        docs = list(Document.objects.filter(purpose=PURPOSE).order_by('pk'))
        if not apply:
            self.stdout.write(f'Would remove {len(docs)} demo document(s). Run with --remove --apply.')
            return
        for doc in docs:
            request = APIRequestFactory().delete(f'/wcapi/document/{doc.pk}/delete/')
            force_authenticate(request, user=admin)
            response = DocumentDeleteView.as_view()(request, document_id=doc.pk)
            if response.status_code >= 300:
                self.stderr.write(f'Not removed: document {doc.pk}: {getattr(response, "data", response.status_code)}')
        left = Document.objects.filter(purpose=PURPOSE).count()
        self.stdout.write(f'Removed {len(docs) - left} demo document(s)' + (f'; {left} could not be.' if left else '.'))
