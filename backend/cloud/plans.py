"""Subscription entitlements. All admission and accounting happens on the server."""
import calendar
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class Plan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=60)
    period: Literal['week', 'month'] = 'week'
    generation: int | None = Field(default=15, ge=0, le=100000)
    retest: int | None = Field(default=10, ge=0, le=100000)
    portfolio: int | None = Field(default=5, ge=0, le=100000)
    concurrent: int = Field(default=1, ge=1, le=10)
    max_job_seconds: int = Field(default=1200, ge=30, le=86400)
    cooldown_seconds: int = Field(default=600, ge=0, le=86400)
    strategies: int | None = Field(default=100, ge=0, le=100000)
    portfolios: int | None = Field(default=20, ge=0, le=10000)


DEFAULT_PLANS = {
    'free': Plan(name='Free', period='month', generation=3, retest=1, portfolio=1,
                 max_job_seconds=300, strategies=5, portfolios=1),
    'starter': Plan(name='Starter', generation=15, retest=10, portfolio=5,
                    strategies=20, portfolios=5),
    'pro': Plan(name='Pro', generation=30, retest=20, portfolio=10,
                concurrent=2, max_job_seconds=1800, cooldown_seconds=300),
    'elite': Plan(name='Elite', generation=60, retest=40, portfolio=20,
                  concurrent=3, max_job_seconds=1800, cooldown_seconds=0,
                  strategies=500, portfolios=100),
}


def period_bounds(period, now):
    date = datetime.fromtimestamp(now, timezone.utc)
    if period == 'week':
        start = (date-timedelta(days=date.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start+timedelta(days=7)
    else:
        start = date.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = start+timedelta(days=calendar.monthrange(start.year, start.month)[1])
    return start.timestamp(), end.timestamp()


class Plans:
    def __init__(self, db):
        self.db = db

    def effective(self, conn, user, now=None):
        now = time.time() if now is None else now
        subscription = conn.execute('SELECT * FROM subscriptions WHERE user_id=?', (user['id'],)).fetchone()
        key = subscription['plan_id'] if subscription else 'free'
        expired = bool(subscription and subscription['expires'] is not None and subscription['expires'] <= now)
        if expired:key = 'free'
        row = conn.execute('SELECT body FROM plans WHERE id=?', (key,)).fetchone()
        config = Plan.model_validate_json(row['body']).model_dump()
        admin = user['role'] == 'admin'
        if admin:
            config.update(name='Admin', generation=None, retest=None, portfolio=None,
                          strategies=None, portfolios=None, cooldown_seconds=0)
        return dict(plan_id='admin' if admin else key, assigned_plan=subscription['plan_id'] if subscription else 'free',
                    expires=subscription['expires'] if subscription else None, expired=expired,
                    unlimited=admin, config=config)

    def snapshot(self, owner):
        now = time.time()
        with self.db.connect() as conn:
            user = conn.execute('SELECT * FROM users WHERE id=?', (owner,)).fetchone()
            if not user:raise HTTPException(404, 'Usuario no encontrado.')
            value = self.effective(conn, user, now)
            start, end = period_bounds(value['config']['period'], now)
            usage = {}
            for kind in ('generation', 'retest', 'portfolio'):
                rows = conn.execute('''SELECT COALESCE(SUM(units),0) AS used,
                    COALESCE(SUM(CASE WHEN started IS NULL THEN units ELSE 0 END),0) AS reserved
                    FROM job_usage WHERE user_id=? AND kind=? AND created>=? AND created<? AND refunded=0''',
                    (owner, kind, start, end)).fetchone()
                limit = value['config'][kind]
                usage[kind] = dict(limit=limit, used=rows['used']-rows['reserved'], reserved=rows['reserved'],
                                   remaining=None if limit is None else max(0, limit-rows['used']))
            last = conn.execute('''SELECT MAX(ended) AS at FROM job_usage WHERE user_id=?
                AND started IS NOT NULL AND refunded=0''', (owner,)).fetchone()['at']
            documents = {kind:conn.execute('SELECT COUNT(*) AS n FROM documents WHERE user_id=? AND kind=?',
                         (owner, kind)).fetchone()['n'] for kind in ('strategy','portfolio')}
        value.update(usage=usage, period_start=start, resets_at=end, documents=documents,
                     cooldown_until=(last+value['config']['cooldown_seconds']) if last else None)
        return value

    def admit(self, conn, user, kind, payload, now):
        value = self.effective(conn, user, now)
        config = value['config']
        units = len(payload.get('strategies', [])) if kind == 'retest' else 1
        if units < 1:raise HTTPException(422, 'El retest requiere al menos un algoritmo.')
        if not value['unlimited']:
            count = conn.execute("SELECT COUNT(*) AS n FROM jobs WHERE user_id=? AND state IN ('QUEUED','RUNNING','STOP_REQUESTED')",
                                 (user['id'],)).fetchone()['n']
            if count >= config['concurrent']:
                raise HTTPException(409, 'Ya alcanzaste las búsquedas simultáneas de tu plan.')
            start, end = period_bounds(config['period'], now)
            used = conn.execute('''SELECT COALESCE(SUM(units),0) AS n FROM job_usage
                WHERE user_id=? AND kind=? AND created>=? AND created<? AND refunded=0''',
                (user['id'], kind, start, end)).fetchone()['n']
            if config[kind] is not None and used+units > config[kind]:
                raise HTTPException(402, 'Cupo agotado para esta operación. Consulta Mi plan y la fecha de renovación.')
            last = conn.execute('''SELECT MAX(ended) AS at FROM job_usage WHERE user_id=?
                AND started IS NOT NULL AND refunded=0''', (user['id'],)).fetchone()['at']
            if last and now < last+config['cooldown_seconds']:
                raise HTTPException(429, 'Tu plan está en descanso. Consulta cuándo puedes volver a calcular en Mi plan.')
        return value, units

    def assign(self, actor, owner, plan_id, expires):
        with self.db.connect(write=True) as conn:
            if conn.postgres:conn.execute('SELECT pg_advisory_xact_lock(1948712202)')
            suffix = ' FOR UPDATE' if conn.postgres else ''
            if not conn.execute('SELECT id FROM users WHERE id=?'+suffix, (owner,)).fetchone():
                raise HTTPException(404, 'Usuario no encontrado.')
            if not conn.execute('SELECT id FROM plans WHERE id=?', (plan_id,)).fetchone():
                raise HTTPException(422, 'Plan no válido.')
            conn.execute('''INSERT INTO subscriptions VALUES(?,?,?,?) ON CONFLICT(user_id)
                DO UPDATE SET plan_id=excluded.plan_id,expires=excluded.expires,updated=excluded.updated''',
                (owner, plan_id, expires, time.time()))
            self.db.audit(conn, actor, 'subscription.assign', owner+':'+plan_id)
        return self.snapshot(owner)

    def listing(self):
        with self.db.connect() as conn:
            return [dict(id=row['id'], **json.loads(row['body'])) for row in conn.execute('SELECT * FROM plans ORDER BY id').fetchall()]

    def edit(self, actor, key, config):
        with self.db.connect(write=True) as conn:
            if conn.postgres:conn.execute('SELECT pg_advisory_xact_lock(1948712202)')
            if not conn.execute('SELECT id FROM plans WHERE id=?', (key,)).fetchone():raise HTTPException(404, 'Plan no encontrado.')
            conn.execute('UPDATE plans SET body=? WHERE id=?', (config.model_dump_json(), key))
            self.db.audit(conn, actor, 'plan.update', key)
