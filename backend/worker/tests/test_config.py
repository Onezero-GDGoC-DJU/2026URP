import boto3
import pytest

from backend.worker.config import Settings


def test_runtime_region_and_credentials_are_not_hardcoded(monkeypatch):
    values = {'DB_HOST': 'db-host', 'DB_PORT': '5432', 'DB_NAME': 'db', 'DB_USER': 'user',
              'DB_PASSWORD': 'do-not-log-this', 'DB_SSLMODE': 'require',
              'QUEUE_URL': 'queue', 'RAW_BUCKET': 'bucket', 'AWS_REGION': 'eu-west-1',
              'AWS_ACCESS_KEY_ID': 'test', 'AWS_SECRET_ACCESS_KEY': 'test'}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv('AWS_DEFAULT_REGION', raising=False)
    settings = Settings.from_env()
    client = boto3.Session(region_name=settings.region).client('sqs')
    assert client.meta.region_name == 'eu-west-1'
    assert settings.db['sslmode'] == 'require'
    assert values['DB_PASSWORD'] not in repr(settings)


def test_missing_configuration_error_never_includes_values(monkeypatch):
    monkeypatch.delenv('DB_HOST', raising=False)
    monkeypatch.setenv('DB_PASSWORD', 'secret-value')
    with pytest.raises(ValueError, match='DB_HOST') as error:
        Settings.from_env()
    assert 'secret-value' not in str(error.value)


@pytest.mark.parametrize('value, expected', [(None, 0), ('', 0), ('90', 90), ('0', 0), ('abc', 0), ('99999', 0)])
def test_backfill_days_defaults_to_full_history(monkeypatch, value, expected):
    for name in ('DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_SSLMODE',
                 'QUEUE_URL', 'RAW_BUCKET', 'AWS_REGION'):
        monkeypatch.setenv(name, 'x')
    if value is None:
        monkeypatch.delenv('BACKFILL_DAYS', raising=False)
    else:
        monkeypatch.setenv('BACKFILL_DAYS', value)
    assert Settings.from_env().backfill_days == expected


@pytest.mark.parametrize('value, enabled', [(None, True), ('on', True), ('off', False), ('OFF', False), ('0', False), ('false', False)])
def test_backfill_can_be_switched_off(monkeypatch, value, enabled):
    for name in ('DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_SSLMODE',
                 'QUEUE_URL', 'RAW_BUCKET', 'AWS_REGION'):
        monkeypatch.setenv(name, 'x')
    if value is None:
        monkeypatch.delenv('BACKFILL', raising=False)
    else:
        monkeypatch.setenv('BACKFILL', value)
    assert Settings.from_env().backfill_enabled is enabled


@pytest.mark.parametrize('hours, days, expected', [(None, None, (6, 7)), ('0', '1', (0, 1)), ('24', '30', (24, 30)),
                                                  ('abc', '0', (6, 7)), ('999', '31', (6, 7))])
def test_reconcile_interval_and_window(monkeypatch, hours, days, expected):
    for name in ('DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_SSLMODE',
                 'QUEUE_URL', 'RAW_BUCKET', 'AWS_REGION'):
        monkeypatch.setenv(name, 'x')
    for name, value in (('RECONCILE_HOURS', hours), ('RECONCILE_DAYS', days)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    settings = Settings.from_env()
    assert (settings.reconcile_hours, settings.reconcile_days) == expected
