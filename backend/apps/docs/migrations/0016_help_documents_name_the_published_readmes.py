"""Four help Documents end by naming a readme file that no user can open. They name the published page instead (Bill,
2027-01-01), as seed_coaching now writes them: wcapi Reference, Pricing Architecture, Cash Application, Journal
Formatter.

Only a body WebClerk shipped is changed, every letter of it: its md5 is one of those seed_coaching has written. A
body a company edited is theirs; it stays, and is printed. Running it twice changes nothing more. Going back puts the
file name back in the bodies this changed.
"""
import hashlib

from django.db import migrations

PAGES = 'https://www.webclerk.com/readmes/#'
#: {slug: [(md5 of a shipped body, the words in it, the words now)]}
SHIPPED = {
    'wcapi-reference': [(md5, 'readmes/wcapi-query-scoping.md.', PAGES + 'architecture-wcapi-query-scoping') for md5 in (
        '2882639aff8c25bf1e78b82ff8c4a905', '55fb55a548ffca1b7921f5a1cd38a28a', '6d9fa382d921d3a3eeea73e3f34d76bf',
        '75b92b0744d927241da4b3eefc3d69be', 'ad8d4749d2c4721bdc1d8674c92b6f2e', 'be80c6b6097c1b1fccacf69b9d30e69a')],
    'pricing-architecture': [
        ('089705fbef217c33750f48edc74268aa', 'apps/products/readmes/pricing_operations.md',
         PAGES + 'transactions-pricing-architecture'),
        *((md5, 'readmes/topics/transactions/pricing-architecture.md', PAGES + 'transactions-pricing-architecture')
          for md5 in ('24a7580eca87115d5b4ba58e7b16a382', 'b11b07c6ff6c95a1281c09df892842db'))],
    'cash-application': [('7a4290d1ba441773ec0d1381353dc68d', 'readmes/topics/transactions/cash-application.md',
                          PAGES + 'transactions-cash-application')],
    'journal-formatter': [(md5, 'readmes/transactions/journal-formatter.md', PAGES + 'transactions-journal-formatter')
                          for md5 in ('d2fafd417ce03a8d184a65520882bc9f', 'd6e26317f5d00fb3cb546fe2e1c2f567')],
}


def _md5(text):
    return hashlib.md5(text.encode()).hexdigest()


def forward(apps, schema_editor):
    Document = apps.get_model('docs', 'Document')
    for doc in Document.objects.filter(slug__in=SHIPPED):
        body = doc.body or ''
        for md5, old, new in SHIPPED[doc.slug]:
            if _md5(body) == md5:
                Document.objects.filter(pk=doc.pk).update(body=body.replace(old, new))
                print(f'  docs.0016 Document {doc.pk} {doc.slug}: names the published page')
                break
        else:
            if any(old in body for _md5_, old, _new in SHIPPED[doc.slug]):
                print(f"  docs.0016 Document {doc.pk} {doc.slug}: the company's own text, left as it is")


def backward(apps, schema_editor):
    Document = apps.get_model('docs', 'Document')
    for doc in Document.objects.filter(slug__in=SHIPPED):
        for md5, old, new in SHIPPED[doc.slug]:
            before = (doc.body or '').replace(new, old)
            if before != doc.body and _md5(before) == md5:
                Document.objects.filter(pk=doc.pk).update(body=before)
                break


class Migration(migrations.Migration):
    dependencies = [('docs', '0015_checklist_purposes')]
    operations = [migrations.RunPython(forward, backward)]
