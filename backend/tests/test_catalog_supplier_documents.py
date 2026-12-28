"""Catalog import keeps the supplier's link and copies no document (Bill, 2026-11-29; C)."""
import pytest
from django.core.management import call_command

from apps.products.models import Item
from apps.sync.models import Connection

pytestmark = pytest.mark.django_db


@pytest.fixture
def media(tmp_path, settings):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    import apps.core.services.image_import as ii
    from pathlib import Path
    ii.MEDIA_ROOT = Path(settings.MEDIA_ROOT)
    return tmp_path


def _source(tmp_path):
    src = tmp_path / 'supplier'
    src.mkdir()
    (src / 'AF-2011.pdf').write_bytes(b'%PDF-1.4 the supplier spec sheet')
    return src


@pytest.mark.parametrize('base_url', ['', 'https://library.example.com'])
def test_a_supplier_document_is_linked_never_copied(media, base_url):
    from apps.core.services.image_import import process_source_files
    item = Item.objects.create(name='Fan', sku='AF-2011', ida='AF-2011')
    conn = Connection.objects.create(name='Supplier', type='manual', status='active', config={
        'base_url': base_url,
        'catalog_config': {'source_path': str(_source(media)), 'match_by': 'sku', 'filename_pattern': '{sku}.pdf'}})
    out = process_source_files(conn.pk, file_type='document')
    assert out['processed'] == 1, out
    item.refresh_from_db()
    [doc] = item.metadata['documents']
    assert doc['external'] is True and 'path' not in doc
    if base_url:
        assert doc['url'] == f'{base_url}/{item.uuid}/documents/AF-2011.pdf'
    else:
        assert doc['source'].endswith('supplier/AF-2011.pdf')
    assert not list((media / 'media').rglob('AF-2011.pdf'))


def test_the_report_lists_old_copies_and_apply_removes_them_not_images(media, capsys, backup_file):
    root = media / 'media' / 'images' / 'item' / 'AF-2011'
    (root / 'documents').mkdir(parents=True)
    (root / 'documents' / 'old.pdf').write_bytes(b'%PDF old copy')
    (root / 'md.jpg').write_bytes(b'image')
    Item.objects.create(name='Fan', sku='AF-2011', ida='AF-2011',
                        metadata={'documents': [{'filename': 'old.pdf', 'path': 'images/item/AF-2011/documents/old.pdf'}]})
    call_command('catalog_document_copies')
    assert 'old.pdf' in capsys.readouterr().out and (root / 'documents' / 'old.pdf').exists()
    call_command('catalog_document_copies', '--apply', '--backup', backup_file)
    assert not (root / 'documents').exists() and (root / 'md.jpg').exists()
    [doc] = Item.objects.get(ida='AF-2011').metadata['documents']
    assert doc == {'filename': 'old.pdf', 'external': True}
