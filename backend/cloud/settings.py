import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret: str
    public_url: str
    data_dir: Path
    history_dir: Path
    production: bool = True
    max_job_seconds: int = 1800
    max_queued_per_user: int = 3
    worker_slots: int = 1
    session_seconds: int = 28800

    def validate(self):
        parsed=urlsplit(self.public_url)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.path not in ('','/') or parsed.query or parsed.fragment:
            raise ValueError('STRATIX_PUBLIC_URL debe ser un origen válido, sin ruta.')
        if len(self.secret)<32 or 'CHANGE_ME' in self.secret:
            raise ValueError('Configura STRATIX_SESSION_SECRET con al menos 32 caracteres aleatorios.')
        if self.production and (parsed.scheme!='https' or not self.database_url.startswith(('postgresql://','postgres://'))):
            raise ValueError('Producción requiere HTTPS y PostgreSQL.')
        if self.production:
            password=urlsplit(self.database_url).password or ''
            if len(password)<24 or 'CHANGE_ME' in password:raise ValueError('Configura una contraseña PostgreSQL aleatoria de al menos 24 caracteres.')
        if not 1<=self.worker_slots<=32 or not 30<=self.max_job_seconds<=86400:
            raise ValueError('Límites de workers/duración no válidos.')
        if not 1<=self.max_queued_per_user<=20 or not 300<=self.session_seconds<=86400:
            raise ValueError('Límites de cola/sesión no válidos.')
        return self

    @property
    def origin(self):return self.public_url.rstrip('/')

    @classmethod
    def from_env(cls):
        return cls(database_url=os.environ['DATABASE_URL'],secret=os.environ['STRATIX_SESSION_SECRET'],
            public_url=os.environ['STRATIX_PUBLIC_URL'],data_dir=Path(os.getenv('STRATIX_CLOUD_DATA','data/cloud')),
            history_dir=Path(os.getenv('STRATIX_HISTORY_DIR','data/history')).resolve(),
            production=os.getenv('STRATIX_ENV','production')=='production',
            max_job_seconds=int(os.getenv('STRATIX_MAX_JOB_SECONDS','1800')),
            max_queued_per_user=int(os.getenv('STRATIX_MAX_QUEUED_PER_USER','3')),
            worker_slots=int(os.getenv('STRATIX_WORKER_SLOTS','1'))).validate()
