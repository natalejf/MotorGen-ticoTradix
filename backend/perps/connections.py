"""Reusable connections, independent of simulator state and execution controllers."""
import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from backend.perps.models import PlanConfig, utc_now_iso
from backend.perps.mfp_api_connector import MFPApiConnector
from backend.perps.security import protect


class ConnectionInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider: Literal['mfp', 'mt5']
    api_key: str = ''
    account_id: str = ''
    login: int = Field(default=0, ge=0)
    server: str = ''
    symbol: str = 'NAS100'


class ConnectionStore:
    def __init__(self, path: Path, mt5):
        self.path, self.mt5 = path, mt5
        self.records = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        # A stored check is historical, never a current live connection.
        for record in self.records.values():
            record['verification'] = {'connected': False, 'ready_live': False, 'error': 'Pendiente de verificar en este arranque.'}

    def public(self, record):
        return {k: v for k, v in record.items() if k != 'encrypted_key'} | {'key_configured': bool(record.get('encrypted_key'))}

    def listing(self):
        return [self.public(r) for r in self.records.values() if not r.get('archived')]

    def get(self, cid):
        if cid not in self.records:
            raise ValueError('Conexión no encontrada.')
        return self.records[cid]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        with tmp.open('w', encoding='utf-8') as f:
            json.dump(self.records, f, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(self.path)

    def upsert(self, req, cid=None):
        old = self.get(cid) if cid else {}
        if old and old['provider'] != req.provider:
            raise ValueError('El proveedor de una conexión no se puede cambiar.')
        key = req.api_key.strip()
        if key and (req.provider != 'mfp' or not key.startswith(('fp_live_', 'fp_test_'))):
            raise ValueError('Usa una API key oficial MFP fp_live_ o fp_test_.')
        cid = cid or uuid.uuid4().hex
        encrypted = protect(key) if key else old.get('encrypted_key', '')
        self.records[cid] = req.model_dump(exclude={'api_key'}) | {
            'id': cid, 'encrypted_key': encrypted,
            'environment': ('sandbox' if key.startswith('fp_test_') else 'live') if key else old.get('environment', 'sin clave'),
            'verification': {'connected': False, 'ready_live': False, 'error': 'Guardada. Verifica la conexión.'}}
        self.save()
        return self.public(self.records[cid])

    def config(self, cid, base=None):
        record = self.get(cid)
        cfg = (base or PlanConfig()).model_copy(deep=True)
        cfg.mode = 'live'
        if record['provider'] == 'mfp':
            cfg.mfp_api_key = protect(record['encrypted_key'], decrypt=True) if record.get('encrypted_key') else ''
            cfg.mfp_account_id, cfg.mfp_symbol = record['account_id'], record['symbol']
        else:
            cfg.mt5_login, cfg.mt5_server, cfg.mt5_symbol = record['login'], record['server'], record['symbol']
        return cfg

    async def verify(self, cid):
        record = self.get(cid)
        cfg = self.config(cid)
        key = cfg.mfp_api_key
        try:
            if record['provider'] == 'mfp':
                connector = MFPApiConnector()
                try:
                    result = await asyncio.wait_for(connector.check_health(cfg), timeout=30)
                finally:
                    await connector.disconnect()
            else:
                result = await asyncio.wait_for(self.mt5.check_health(cfg), timeout=15)
                result['ready_live'] = bool(result.get('connected') and not result.get('error'))
        except Exception as exc:
            result = {'connected': False, 'ready_live': False, 'error': str(exc) or 'Tiempo de verificación agotado.'}
        if key:
            # Server errors must not echo credentials into logs or persisted telemetry.
            result = json.loads(json.dumps(result).replace(key, '[oculta]'))
        record['verification'] = result | {'checked_at': utc_now_iso()}
        self.save()
        return self.public(record)
