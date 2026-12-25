"""The signing key: every sign-in token, Athena stamp and import approval is signed with SECRET_KEY.

Whoever knows it can sign in as anyone, so an installation has a key of its own or does not start
(settings.py calls ``checked``). There is no default, in any mode.

An installer makes the key, before anything else runs, without Django installed:

    python3 -I common/signing_key.py .env

It writes a random SECRET_KEY into that file when the file has none, or one this repository once
published; sets the file to its owner only (600); and never prints the key. A key of the
installation's own is never replaced: changing one signs everybody out and voids Athena's stamps.
"""
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

MIN_LENGTH = 50
MIN_DISTINCT = 10

#: Every value this repository has ever published as a key (template, container files since
#: deleted, settings default, tests). Anyone can read them. Add to this list; never take one out.
PUBLISHED = frozenset({
    'insecure-dev-test-key',
    'change-me-generate-a-real-key',
    'docker-dev-key-change-in-production',
    'generate-a-random-key-here',
    'build-only',
})

HOW = 'Give this installation its own: python3 -I common/signing_key.py .env (in the backend folder).'


class UnsafeKey(RuntimeError):
    """The installation has no signing key that only it knows."""


def problem(key: str) -> str:
    """What is wrong with the key, or ''. Never contains the key."""
    key = (key or '').strip()
    if not key:
        return 'SECRET_KEY is not set'
    if key in PUBLISHED:
        return 'SECRET_KEY is a placeholder printed in the WebClerk source, so anyone can read it'
    if len(key) < MIN_LENGTH:
        return f'SECRET_KEY is shorter than {MIN_LENGTH} characters'
    if len(set(key)) < MIN_DISTINCT:
        return f'SECRET_KEY has fewer than {MIN_DISTINCT} different characters'
    return ''


def checked(key: str) -> str:
    """The key, or UnsafeKey: the server refuses to start."""
    wrong = problem(key)
    if wrong:
        raise UnsafeKey(f'{wrong} — refusing to start. {HOW}')
    return key


def new_key() -> str:
    # URL-safe characters only: nothing .env or sed would read as its own.
    return secrets.token_urlsafe(64)


_LINE = re.compile(r'^\s*(?:export\s+)?SECRET_KEY\s*=(.*)$')


def ensure(path: Path) -> bool:
    """Put a key in the env file when it has none of its own. True when one was written."""
    path = path.resolve()                        # a link stays a link: its target is written
    lines = path.read_text().splitlines() if path.exists() else []
    found = [m.group(1).strip().strip('"\'') for m in map(_LINE.match, lines) if m]
    if len(found) > 1:
        raise UnsafeKey(f'{path} names SECRET_KEY {len(found)} times. Keep one line and run this again.')
    current = found[0] if found else ''
    if current and current not in PUBLISHED:
        wrong = problem(current)
        if wrong:
            raise UnsafeKey(f'{wrong}. It was not made by an installer, so it is left as it is: remove its line '
                            f'from {path} and run this again. Everyone signs in again afterwards.')
        os.chmod(path, 0o600)
        return False
    line = f'SECRET_KEY={new_key()}'
    out = [line if _LINE.match(old) else old for old in lines] if found else [*lines, line]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.env.')      # mkstemp: owner only from the start
    with os.fdopen(fd, 'w') as fh:
        fh.write('\n'.join(out) + '\n')
    os.replace(tmp, path)
    return True


def main(argv: list) -> int:
    if len(argv) != 1:
        print('usage: python3 -I common/signing_key.py <env file>', file=sys.stderr)
        return 2
    try:
        written = ensure(Path(argv[0]))
    except (UnsafeKey, OSError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return 1
    print('Signing key: made for this installation (not shown).' if written
          else 'Signing key: this installation has its own.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
