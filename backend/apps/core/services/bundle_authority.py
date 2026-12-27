"""What a Setting or a Report from a file may hold: one rule for every importer.

    refuse_authority(settings=[row, …], reports=[row, …])

A file brings definitions: layouts, lists, defaults, forms. It does not bring authority. Who may
read, change, create or delete what (a ``wc:model`` Setting's ``config.access``), where a hook may
attach (``wc:hook_points``), the security policy (``wc:security``) and a Report's hooks
(``config.hooks``) are set on the installation, by a person whose role allows it.

The one exception is this release's own files (SHIPPED, in backend/): an installation is given its
first access lists by them. A row passes when the authority it carries is exactly what a shipped
file carries for that record, so a file is judged by its content and never by a caller's word for
where it came from.

It writes nothing and raises one AuthorityRefused naming every row that is wrong (``wrong`` is the
whole list; the message shows the first twenty). Called by bundle_import._load for every bundle
that is not the operator's own at the shell, and for the demo loader to call on a file's settings.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

BACKEND = Path(__file__).resolve().parents[3]
#: This release's own bundles. What they carry of authority is what a file may carry.
SHIPPED = ('init-bundle.json', 'settings-bundle.json', 'demo-bundle.json')
#: Settings that are authority whole, by purpose.
AUTHORITY_PURPOSES = ('wc:hook_points', 'wc:security')
SHOWN = 20


class AuthorityRefused(ValueError):
    def __init__(self, wrong: list[str]):
        self.wrong = list(wrong)
        more = f' (and {len(self.wrong) - SHOWN} more)' if len(self.wrong) > SHOWN else ''
        super().__init__('; '.join(self.wrong[:SHOWN]) + more)


def _here(row: dict) -> dict[str, Any]:
    """What the Setting a row's uuid names is in this database: {purpose, parent_model}, or {}."""
    from django.core.exceptions import ValidationError
    from apps.core.models import Setting
    try:
        return Setting.objects.filter(uuid=row.get('uuid')).values('purpose', 'parent_model').first() or {}
    except (ValueError, TypeError, ValidationError):
        return {}                               # not a uuid: it names no record here


def setting_authority(row: dict) -> dict[str, Any]:
    """The part of a Setting row that is authority, by leaf: {} when it carries none."""
    config = row.get('config') if isinstance(row.get('config'), dict) else {}
    if row.get('purpose') in AUTHORITY_PURPOSES:
        return {'config': config} if config else {}
    if row.get('purpose') in ('wc:company_profile', None, ''):
        # Whether an agent signs off is the owner's and an admin's to say. false is as shipped.
        block = config.get('sign_off')
        if block and block != {'agents': False}:
            return {'config.sign_off': block}
    return {'config.access': config['access']} if config.get('access') else {}


def report_authority(row: dict) -> dict[str, Any]:
    config = row.get('config') if isinstance(row.get('config'), dict) else {}
    return {'config.hooks': config['hooks']} if config.get('hooks') else {}


def _keys(row: dict) -> list[tuple]:
    """How a row is known in a shipped file: by its uuid. A Setting that carries role access is known
    by its purpose and model only: access is written for one model, and a uuid beside another
    model's name would pass that model's access as this one's (review of fix/w13, F1)."""
    if 'config.access' in setting_authority(row):
        return [('definition', row['purpose'], row['parent_model'])] if row.get('purpose') and row.get('parent_model') else []
    keys = [('uuid', str(row['uuid']))] if row.get('uuid') else []
    if row.get('purpose') and row.get('parent_model'):
        keys.append(('definition', row['purpose'], row['parent_model']))
    return keys


def _canon(value) -> str:
    return json.dumps(value, sort_keys=True, default=str)


@lru_cache(maxsize=1)
def _shipped() -> dict[str, set]:
    """{'setting' | 'report': {(key, the authority it carries, canonical)}} over the shipped files."""
    found: dict[str, set] = {'setting': set(), 'report': set()}
    for name in SHIPPED:
        path = BACKEND / name
        if not path.exists():
            continue
        bundle = json.loads(path.read_text(encoding='utf-8'))
        for kind, part, authority in (('setting', 'settings', setting_authority), ('report', 'reports', report_authority)):
            for row in bundle.get(part) or []:
                if isinstance(row, dict) and authority(row):
                    found[kind] |= {(key, _canon(authority(row))) for key in _keys(row)}
    return found


def refuse_authority(settings: Iterable[dict] = (), reports: Iterable[dict] = ()) -> None:
    """Raise AuthorityRefused unless every row carries no authority, or exactly a shipped file's."""
    wrong = []
    for kind, rows, authority in (('setting', settings, setting_authority), ('report', reports, report_authority)):
        for row in rows or ():
            if not isinstance(row, dict):
                continue                        # not a record: the importer says so
            if kind == 'setting' and (here := _here(row)):
                # Judged by what the record is here, not by the file's word for it (review of
                # fix/w13, P2: a row with the uuid of the hook-points Setting and no purpose
                # passed as carrying none, and its keys were merged in).
                if row.get('purpose') != here['purpose']:
                    wrong.append(f'setting {row.get("ida") or row.get("name") or row["uuid"]}: its uuid is a '
                                 f'{here["purpose"]} Setting here and the row says purpose '
                                 f'{row.get("purpose")!r}. A file does not change what a Setting is; send '
                                 f'the row with the purpose the record has')
                    continue
            else:
                here = {}
            carried = authority(row)
            if not carried:
                continue
            if here and 'config.access' in carried and row.get('parent_model') != here['parent_model']:
                # The loader finds the record by uuid and merges into it, whatever model the row names.
                wrong.append(f'setting {row.get("ida") or row.get("name") or row["uuid"]}: its uuid is the '
                             f'{here["parent_model"] or "(no model)"} Setting here and the row brings role access '
                             f'for {row.get("parent_model") or "(no model)"}. Role access is written for one model; '
                             f'send the row with the uuid of that model\'s Setting')
                continue
            if any((key, _canon(carried)) in _shipped()[kind] for key in _keys(row)):
                continue
            name = row.get('ida') or row.get('name') or row.get('uuid') or '(unnamed)'
            what = ('role access' if 'config.access' in carried
                    else 'hooks' if 'config.hooks' in carried else f'{row.get("purpose")} settings')
            wrong.append(f'{kind} {name}: {", ".join(sorted(carried))} carries {what}, which is set on this '
                         f'installation by a person whose role allows it, never by a file')
    if wrong:
        raise AuthorityRefused(wrong)


def refuse_authority_in(bundle) -> None:
    """refuse_authority for a bundle as the importers hold it: {settings, reports}, or a list
    of Settings (a settings file)."""
    if isinstance(bundle, list):
        return refuse_authority(settings=bundle)
    if isinstance(bundle, dict):
        settings = bundle.get('settings', bundle.get('records'))
        return refuse_authority(settings=settings if isinstance(settings, list) else (),
                                reports=bundle.get('reports') if isinstance(bundle.get('reports'), list) else ())
