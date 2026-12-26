"""The manifest beside each package file: what is in it, which version it is, and the sha256 of the file.

A package is what an installation is loaded from: init-bundle.json (every new installation) and
demo-bundle.json (the sample company), or a dataset pack_demo_bundle wrote. ``x.json`` has its manifest in
``x.manifest.json``. The packers write it, with stamp(); the loaders read a package by read(), which stops on
a missing manifest or a file that is not the one it describes. Nothing is asked of WC_HQ for that: an
installation verifies the files it was given (Bill, 2026-09-27: WC_HQ's signature is never required to
function). So it catches a file that was damaged, cut short or edited by hand, not a forged pair.

``version`` goes up by one each time the file changes, and is what WC_HQ's Document record names, with the
time and the commit, as the approved copy (Q688). A file changed by hand is stamped with ``stamp_packages``.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

#: The keys of an init file that hold records, and their models, in the order they are loaded.
PARTS = {'gl_accounts': 'accounts.GlAccount', 'currencies': 'accounts.Currency', 'settings': 'core.Setting',
         'reports': 'core.Report'}
#: Of these models each record is listed by name: they are what running code asks for.
DEFINITIONS = ('core.Setting', 'core.Report', 'accounts.GlAccount', 'accounts.Term', 'accounts.Currency', 'docs.Document')
WHAT = {
    'new': 'What every new installation starts from. No company, person or transaction is in it.',
    'demo-baseline': 'SAMPLE DATA: an invented company, its people, items and transactions, for training. Not real.',
}


class PackageRefused(ValueError):
    pass


def manifest_path(path) -> Path:
    return Path(path).with_suffix('.manifest.json')


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def rows(bundle: dict) -> dict[str, list]:
    """{model label: its rows}, wherever the file keeps them."""
    out = {label: list(bundle.get(key) or []) for key, label in PARTS.items()}
    data = bundle.get('data') or {}
    if not isinstance(data, dict) or not all(isinstance(held, list) for held in data.values()):
        raise PackageRefused('Its data is not lists of records, by model.')
    for label, held in data.items():
        out[label] = out.get(label, []) + list(held)
    return {label: held for label, held in out.items() if held}


def _commit() -> str:
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).parent, check=True,
                              capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:
        raise PackageRefused('No package written: its manifest names the commit it was packed from, and git '
                             'does not answer here. Pack from a checkout.') from e


def stamp(path, *, commit: Optional[str] = None) -> dict:
    """Write the manifest of the file as it is now; the same file keeps the manifest it has."""
    path, where = Path(path), manifest_path(path)
    raw = path.read_bytes()
    before = json.loads(where.read_text()) if where.exists() else {}
    if before.get('files', {}).get(path.name, {}).get('sha256') == _sha256(raw):
        return before
    bundle = json.loads(raw)
    held = rows(bundle)
    package = bundle.get('demo_source_tag') or 'new'
    manifest = {
        'package': package,
        'what': WHAT.get(package, f'A dataset tagged {package}, loaded with load_demo_data.'),
        'version': before.get('version', 0) + 1,
        'commit': _commit() if commit is None else commit,
        'dt_packed': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'files': {path.name: {'sha256': _sha256(raw), 'bytes': len(raw)}},
        'counts': {label: len(held[label]) for label in sorted(held)},
        'settings': dict(sorted(Counter(row.get('purpose') or '' for row in held.get('core.Setting', [])).items())),
        'definitions': {label: sorted(str(row.get('ida') or row.get('name') or row.get('uuid')) for row in held[label])
                        for label in DEFINITIONS if held.get(label)},
    }
    where.write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + '\n')
    return manifest


def read(path) -> dict:
    """The package's content, once the file is the one its manifest describes. PackageRefused if not."""
    path, where = Path(path), manifest_path(path)
    if not path.exists():
        raise PackageRefused(f'{path} is not there.')
    if not where.exists():
        raise PackageRefused(f'{path.name} has no manifest ({where.name}), so nothing says it is whole. '
                             'Fetch the two files together from the release.')
    raw = path.read_bytes()
    try:
        said = json.loads(where.read_text())['files'][path.name]['sha256']
    except (ValueError, KeyError, TypeError) as e:
        raise PackageRefused(f'{where.name} does not say what {path.name} should be. Fetch both again.') from e
    if said != _sha256(raw):
        raise PackageRefused(f'{path.name} is not the file its manifest describes: it was changed or cut short. '
                             'Fetch both again; if the change is yours, run stamp_packages.')
    return json.loads(raw)
