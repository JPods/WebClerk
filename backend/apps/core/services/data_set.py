"""What this data is: live, demo, training or dev — asked in one place.

The server's ``.env`` says it (``DATA_SET_KIND``) and so does the database (the company profile's
``config.data_set.kind``). ``.env`` describes the server, not the data: pointed at a customer's
database it would still say demo. So a kind other than live is believed only when both say the
same one; missing or different means live, and what is refused on live data is refused.

``manage.py mark_data_set`` writes the database's side. ``settings.py`` asks ``.env`` alone, for
DEBUG, because it runs before there is a database to ask.
"""
from __future__ import annotations

LIVE = 'live'
DEMO = 'demo'
KINDS = (LIVE, DEMO, 'training', 'dev')
#: Kinds whose journal a repair may rewrite (Bill, 2026-09-26: demo, training and dev only; a
#: live company's journal is never deleted).
DISPOSABLE = (DEMO, 'training', 'dev')


def database_kind() -> str:
    """What the company profile says; '' when it says nothing. Read from the database, not the
    cache: a copied or restored database answers for itself."""
    from apps.core.models import Setting
    config = (Setting.objects.filter(purpose='wc:company_profile', is_active=True)
              .values_list('config', flat=True).first())
    block = config.get('data_set') if isinstance(config, dict) else None
    kind = block.get('kind') if isinstance(block, dict) else None
    return kind.strip().lower() if isinstance(kind, str) else ''


def clear_demo_mark() -> bool:
    """Take the demo mark off the company profile, once no demo row is left (remove_demo_data).
    From then on the data is live, whatever ``.env`` says. True when there was a mark to take off;
    training and dev were said for another reason and stay."""
    from apps.core.models import Setting
    from apps.core.services.door import Actor
    from apps.core.services.save import save_record
    if database_kind() != DEMO:
        return False
    profile = Setting.objects.filter(purpose='wc:company_profile', is_active=True).first()
    save_record(Actor.system(source='command'),      # a save merges config: '' says nothing
                {'id': profile.pk, 'config': {'data_set': {'kind': ''}}}, model_key='setting')
    if database_kind():
        raise RuntimeError('The company profile kept its demo mark.')
    return True


def server_kind() -> str:
    """What ``.env`` says."""
    from django.conf import settings
    return str(settings.DATA_SET_KIND or LIVE).strip().lower()


def data_set_kind() -> str:
    """The kind both agree on; live when they do not."""
    kind = server_kind()
    return kind if kind in DISPOSABLE and database_kind() == kind else LIVE


def is_demo() -> bool:
    return data_set_kind() == DEMO


def is_disposable() -> bool:
    return data_set_kind() in DISPOSABLE


def require_disposable(what: str) -> None:
    """The one refusal of a command that makes, deletes or rewrites business records (Bill, Q569): it runs on
    demo, training or dev data only. ``what`` says what the command does, as in 'delete every order'. A command
    whose whole work is sample records asks it first, a dry run included, so the answer is the same from the
    shell, from Admin Tools and from another command."""
    from django.core.management.base import CommandError
    if not is_disposable():
        raise CommandError(f'Nothing was changed. This would {what}, and this is live data: it runs on a demo, '
                           f'training or dev database only. {disagreement()}')


def sources_agree() -> bool:
    """Both say live, or both say the same other kind. Nothing said, or a word that is no kind,
    is live. Outgoing mail asks this: treated as live, data that one side calls demo would mail
    real people (common/outbound_mail.py)."""
    server, database = (k if k in DISPOSABLE else LIVE for k in (server_kind(), database_kind()))
    return server == database


def disagreement() -> str:
    """Why the data is treated as live, for a refusal to say."""
    return (f"The server's .env says {server_kind()!r} (DATA_SET_KIND) and the database says "
            f"{database_kind() or 'nothing'!r} (company profile config.data_set.kind).")
