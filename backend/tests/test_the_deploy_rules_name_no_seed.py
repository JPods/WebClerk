"""The deploy rules on the local server's Connection run migrate and no seed: seed_freshstart is for a new
database, and on an established one it writes over what the company has set."""
from apps.core.management.commands.seed_connections import CONNECTIONS


def test_no_shipped_connection_says_to_seed_after_a_deploy():
    deploy = [c['rules']['deploy'] for c in CONNECTIONS if 'deploy' in c.get('rules', {})]
    assert deploy and all(d['run_migrations'] is True and d['seed_after_migrate'] is False for d in deploy)
    assert 'seed_freshstart' not in repr(CONNECTIONS)
