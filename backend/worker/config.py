import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    db: dict = field(repr=False)
    queue_url: str
    raw_bucket: str
    region: str
    app_id: str
    app_key_file: str
    backfill_days: int = 0  # 과거 기록 기간(일). 0 = 전체 기록
    backfill_enabled: bool = True  # BACKFILL=off 이면 과거 기록을 가져오지 않는다
    reconcile_hours: int = 6  # 정기 reconcile 간격(시간). 0 = 정기 실행 끔 (관리자 요청은 실행)
    reconcile_days: int = 7   # reconcile이 다시 읽는 최근 기간(일)

    @classmethod
    def from_env(cls):
        names = ('DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_USER', 'DB_PASSWORD',
                 'DB_SSLMODE', 'QUEUE_URL', 'RAW_BUCKET', 'AWS_REGION')
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise ValueError('Missing configuration: ' + ', '.join(missing))
        db = {key: os.environ[name] for key, name in (
            ('host', 'DB_HOST'), ('port', 'DB_PORT'), ('dbname', 'DB_NAME'),
            ('user', 'DB_USER'), ('password', 'DB_PASSWORD'), ('sslmode', 'DB_SSLMODE'))}
        days = os.environ.get('BACKFILL_DAYS', '').strip()
        hours = os.environ.get('RECONCILE_HOURS', '').strip()
        window = os.environ.get('RECONCILE_DAYS', '').strip()
        return cls(db, os.environ['QUEUE_URL'], os.environ['RAW_BUCKET'], os.environ['AWS_REGION'],
                   os.environ.get('GITHUB_APP_ID', ''),
                   os.environ.get('GITHUB_APP_PRIVATE_KEY_FILE', '/run/secrets/github-app-key'),
                   backfill_days=int(days) if days.isdigit() and int(days) <= 3650 else 0,
                   backfill_enabled=os.environ.get('BACKFILL', '').strip().lower() not in ('off', '0', 'false'),
                   reconcile_hours=int(hours) if hours.isdigit() and int(hours) <= 168 else 6,
                   reconcile_days=int(window) if window.isdigit() and 1 <= int(window) <= 30 else 7)


MIGRATIONS = Path(__file__).resolve().parents[1] / 'migrations'
