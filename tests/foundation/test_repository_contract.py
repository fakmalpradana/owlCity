from pathlib import Path

import yaml


def test_generated_and_source_inputs_are_ignored() -> None:
    lines = set(Path('.gitignore').read_text().splitlines())
    assert {'data/', '*.pdf', '.DS_Store', '.env', '.env.*', '!.env.example',
            'storage/', '*.log', '__pycache__/', '.pytest_cache/'} <= lines


def test_compose_has_one_database_authority_and_all_healthchecks() -> None:
    compose = yaml.safe_load(Path('compose.yaml').read_text())
    assert set(compose['services']) == {'db', 'redis', 'api', 'worker', 'web'}
    assert compose['services']['db']['image'] == '${CITYDB_IMAGE:-owlcity/3dcitydb-pg:5.1.0-arm64}'
    assert compose['services']['db']['platform'] == '${CITYDB_PLATFORM:-linux/arm64}'
    assert all('healthcheck' in compose['services'][name] for name in compose['services'])
    assert 'postgres' not in compose['services']


def test_make_exposes_required_targets() -> None:
    makefile = Path('Makefile').read_text()
    for target in ('setup:', 'dev:', 'stop:', 'logs:', 'test:', 'lint:'):
        assert target in makefile
    setup_body = makefile.split('setup:', 1)[1].split('\ndev:', 1)[0]
    assert 'docker compose up -d --wait --wait-timeout 300' in setup_body
    assert 'http://localhost:3000' in setup_body
    assert 'http://localhost:8000/api/v1/health' in setup_body
