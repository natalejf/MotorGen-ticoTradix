"""Native MFP assignments using Stratix signals, without MT5/NinjaTrader.

Observation is the default. Supported live exits are broker-side brackets;
unsupported semantics are rejected before activation rather than approximated.
"""
import asyncio
import datetime as dt
import json
import time
import uuid
from pathlib import Path
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field

from backend.backtester import Backtester
from backend.copy_trading import compatibility
from backend.execution_contract import TIMING, TF_SECONDS, align_higher_signals
from backend.historical_data import atomic_json
from backend.indicators import indicator_engine
from backend.perps.market_feed import MFPMarketFeed
from backend.perps.mfp_api_connector import MFPApiConnector
from backend.perps.models import CopierProgress
from backend.perps.funded_rules_guardian import FundedRulesGuardian
from backend.portfolio import StrategyRecord
from backend.strategy import Strategy


class AssignmentRequest(BaseModel):
    strategy_id: str
    connection_id: str
    symbol: str = Field(min_length=1,max_length=40)
    mode: Literal['observe','live'] = 'observe'
    risk_usd: float = Field(default=10,gt=0,le=10000,allow_inf_nan=False)
    max_notional_usd: float = Field(default=1000,gt=0,le=1000000,allow_inf_nan=False)
    max_daily_loss_usd: float = Field(default=30,gt=0,le=100000,allow_inf_nan=False)
    leverage: int = Field(default=2,ge=1,le=100)


def mfp_compatibility(strategy):
    reasons=compatibility(strategy)
    if strategy.entry_order_type!='MARKET':
        reasons.append('Este adaptador MFP inicial requiere entrada MARKET; LIMIT/STOP necesitan reconciliación de pendientes.')
    if strategy.exit_mode not in ('ATR_CLASSIC','PIPS_FIXED','PCT_EXIT'):
        reasons.append('En MFP están habilitadas salidas ATR_CLASSIC, PIPS_FIXED y PCT_EXIT con SL/TP del servidor.')
    if strategy.modifier_trailing or strategy.modifier_breakeven:
        reasons.append('Trailing y breakeven requieren el adaptador de modificación de protecciones MFP.')
    if strategy.sizing_mode not in ('FIXED_RISK','FIXED_CASH'):
        reasons.append('MFP usa riesgo monetario; los lotes MT5 y contratos NinjaTrader no son tamaños equivalentes.')
    if strategy.mtf_timeframe and TF_SECONDS.get(strategy.mtf_timeframe,0)<=TF_SECONDS.get(strategy.timeframe,0):
        reasons.append('La confirmación debe tener una temporalidad superior a la señal.')
    if any(name.startswith('MACRO_') for name in strategy.get_used_indicators()):
        reasons.append('Los indicadores macro no están habilitados en este adaptador MFP.')
    return list(dict.fromkeys(reasons))


class MFPAlgorithms:
    def __init__(self, service):
        self.service=service
        self.path=service._state_path.with_name('algorithms.json')
        self.records=json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
        self.feeds={}
        self.connectors={}
        self.engine=Backtester()
        for record in self.records.values():
            record['enabled']=False
            if record.get('journal'):
                record['error']='Ejecución interrumpida. Reconciliar client_order_id antes de reactivar.'

    def save(self):
        atomic_json(self.path,self.records)

    @staticmethod
    def trading_day():
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo('America/New_York')).date().isoformat()

    def listing(self):
        return list(self.records.values())

    def catalogue(self):
        from backend import copy_trading as store
        result=[]
        saved_records=StrategyRecord.list_all()
        known={s.get('strategy',s).get('id') for s in saved_records}
        # Existing execution sessions retain immutable algorithm specifications even
        # when the separate library entry has been moved or is not available.
        for deployment in sorted(store.listing('deployment'),key=lambda r:r.get('created_at',0),reverse=True):
            if deployment.get('source_type')!='strategy':
                continue
            for item in deployment.get('strategies',[]):
                spec=item.get('strategy',{})
                if spec.get('id') and spec['id'] not in known and not spec['id'].startswith('stx_'):
                    saved_records.append({'strategy':spec,'from_session':True})
                    known.add(spec['id'])
        for saved in saved_records:
            try:
                strategy=Strategy.from_dict(saved.get('strategy',saved))
                result.append({'id':strategy.id,'name':strategy.name,'symbol':strategy.symbol,'timeframe':strategy.timeframe,
                    'reasons':mfp_compatibility(strategy),'signal_timing':TIMING,'from_session':bool(saved.get('from_session'))})
            except (ValueError,KeyError):
                continue
        return result

    def get(self,key):
        if key not in self.records:
            raise ValueError('Asignación MFP no encontrada.')
        return self.records[key]

    def config(self,record):
        store=self.service.connection_store
        if store.get(record['connection_id'])['provider']!='mfp':
            raise ValueError('Selecciona una conexión MFP.')
        cfg=store.config(record['connection_id'])
        cfg.mfp_symbol=record['symbol']
        cfg.prop_max_leverage=record['leverage']
        return cfg

    def create(self,req):
        try:
            saved=StrategyRecord.load(req.strategy_id).data
            strategy=Strategy.from_dict(saved.get('strategy',saved))
        except FileNotFoundError:
            from backend import copy_trading as store
            candidates=sorted(store.listing('deployment'),key=lambda r:r.get('created_at',0),reverse=True)
            spec=next((item['strategy'] for d in candidates if d.get('source_type')=='strategy'
                for item in d.get('strategies',[]) if item.get('strategy',{}).get('id')==req.strategy_id),None)
            if spec is None:
                raise ValueError('El algoritmo no está guardado ni tiene una especificación en sesiones anteriores.')
            strategy=Strategy.from_dict(spec)
        reasons=mfp_compatibility(strategy) if req.mode=='live' else []
        if strategy.timeframe not in TF_SECONDS or any(name.startswith('MACRO_') for name in strategy.get_used_indicators()):
            reasons.append('La observación MFP requiere temporalidad compatible y reglas sin indicadores macro.')
        if reasons:
            raise ValueError(' · '.join(reasons))
        record=req.model_dump() | {'id':uuid.uuid4().hex,'name':strategy.name,'strategy':strategy.to_dict(),
            'enabled':False,'error':'','journal':{},'position':None,'last_bar':'','analysis':{},'history':[]}
        self.config(record)  # Validate provider/connection exists, without transmitting credentials.
        self.records[record['id']]=record
        self.save()
        return record

    def resources(self,record):
        cfg=self.config(record)
        if not cfg.mfp_api_key.startswith('fp_live_'):
            raise ValueError('El feed de mercado MFP requiere una API key live, incluso para observación. No se envían órdenes en observación.')
        key=record['connection_id']
        if key not in self.feeds or self.feeds[key].key!=cfg.mfp_api_key:
            if key in self.feeds:
                raise RuntimeError('La credencial cambió; reinicia el servicio para reconectar el feed de forma segura.')
            self.feeds[key]=MFPMarketFeed(cfg.mfp_api_key)
            self.connectors[key]=MFPApiConnector()
        return cfg,self.feeds[key],self.connectors[key]

    async def analyze(self,key):
        record=self.get(key)
        cfg,feed,connector=self.resources(record)
        market=await connector.resolve_market(cfg)
        strategy=Strategy.from_dict(record['strategy'])
        frame=await feed.bars(market,strategy.timeframe)
        buys,sells=self.engine.generate_signal_arrays(frame,strategy)
        buy,sell=bool(buys[-1]),bool(sells[-1])
        if strategy.mtf_timeframe:
            higher=await feed.bars(market,strategy.mtf_timeframe)
            hb,hs=self.engine.generate_signal_arrays(higher,strategy)
            ab,ass=align_higher_signals(frame.index,strategy.timeframe,higher.index,strategy.mtf_timeframe,hb,hs)
            buy,sell=buy and bool(ab[-1]),sell and bool(ass[-1])
        atr=float(indicator_engine.atr(frame,14).iloc[-1])
        analysis={'market_id':market['market_id'],'timeframe':strategy.timeframe,'last_closed_bar':frame.index[-1].isoformat(),
            'decision_at':(frame.index[-1]+pd.Timedelta(seconds=TF_SECONDS[strategy.timeframe])).isoformat(),
            'bars':len(frame),'buy':buy,'sell':sell,'atr':atr,'signal_timing':TIMING,
            'checked_at':dt.datetime.now(dt.timezone.utc).isoformat(),'mode':record['mode']}
        record['analysis']=analysis
        record['error']=''
        self.save()
        return analysis

    async def toggle(self,key,enabled):
        record=self.get(key)
        if not enabled:
            record['enabled']=False
            self.save()
            return record
        if record.get('journal'):
            raise ValueError('Hay una orden sin reconciliar; no se reintenta.')
        if record['mode']=='live':
            cfg,_,connector=self.resources(record)
            if not cfg.mfp_account_id:
                raise ValueError('Selecciona una cuenta MFP accesible antes de activar ejecución live.')
            health=await connector.check_health(cfg)
            if not health.get('ready_live'):
                raise ValueError(health.get('error') or 'Cuenta MFP no lista.')
            for other in self.records.values():
                if other['id']==key or other['mode']!='live' or not (other['enabled'] or other['position'] or other['journal']):
                    continue
                if self.config(other).mfp_account_id==cfg.mfp_account_id:
                    raise ValueError('La cuenta está reservada a otro algoritmo MFP.')
            copier=self.service
            if copier.config.mode=='live' and copier.config.mfp_account_id==cfg.mfp_account_id:
                raise ValueError('La cuenta está configurada en el copiador. Usa otra cuenta o retira ese vínculo antes de operar directamente.')
            if await connector.get_open_prop_position(cfg):
                raise ValueError('La cuenta ya tiene una posición en este mercado; no se mezcla con el algoritmo.')
            record.setdefault('initial_equity',float(health['equity']))
            record.setdefault('peak_equity',float(health['equity']))
            if record.get('baseline_day')!=self.trading_day():
                record['baseline_equity']=float(health['equity'])
                record['baseline_day']=self.trading_day()
                record['daily_entries']=0
        analysis=await self.analyze(key)
        # Arming is not a fresh bar event: never replay a signal from before activation.
        record['last_bar']=analysis['last_closed_bar']
        record['enabled']=True
        self.save()
        return record

    async def cycle(self,record):
        if record.get('journal'):
            return
        if record.get('position'):
            cfg,_,connector=self.resources(record)
            position=await connector.get_position(cfg,record['position']['position_id'])
            if position.get('status')=='closed':
                record['history'].insert(0,{'position_id':position['id'],'realized_pnl':position.get('realized_pnl'),
                    'fees':position.get('fees'),'funding':position.get('funding'),'closed_at':position.get('closed_at')})
                record['history']=record['history'][:100]
                record['position']=None
                self.save()
            else:
                if record['enabled']:
                    analysis=await self.analyze(record['id'])
                    opposite=analysis['sell'] if position.get('side')=='long' else analysis['buy']
                    strategy=Strategy.from_dict(record['strategy'])
                    now=dt.datetime.now(dt.timezone.utc)
                    scheduled=(strategy.close_before_weekend and now.weekday()==4 and now.hour>=20) or (strategy.close_before_ny_close and now.hour==20 and now.minute>=55)
                    if opposite or scheduled:
                        client_id='stxa-close-'+uuid.uuid4().hex[:16]
                        record['journal']={'client_order_id':client_id,'stage':'closing','position_id':record['position']['position_id']}
                        record['last_bar']=analysis['last_closed_bar']
                        self.save()
                        if not await connector.close_position(cfg,record['position']['position_id'],client_id):
                            raise RuntimeError('Cierre MFP pendiente; reconciliar antes de continuar.')
                        record['journal']={}
                        self.save()
                return  # Brackets remain on server; opposite exits target only the registered position.
        if not record['enabled']:
            return
        analysis=await self.analyze(record['id'])
        bar=analysis['last_closed_bar']
        if record['last_bar']==bar:
            return
        record['last_bar']=bar
        self.save()  # Persist the decision BEFORE any order request.
        if not analysis['buy'] and not analysis['sell'] or record['mode']=='observe':
            return
        cfg,_,connector=self.resources(record)
        health=await connector.check_health(cfg)
        if not health.get('ready_live'):
            raise RuntimeError(health.get('error') or 'Cuenta MFP no lista.')
        if self.trading_day()!=record['baseline_day']:
            record['baseline_day']=self.trading_day()
            record['baseline_equity']=health['equity']
            record['daily_entries']=0
        strategy=Strategy.from_dict(record['strategy'])
        equity=float(health['equity'])
        record['peak_equity']=max(record.get('peak_equity',equity),equity)
        daily_delta=equity-float(record['baseline_equity'])
        if strategy.max_daily_loss_pct>0 and -daily_delta>=float(record['baseline_equity'])*strategy.max_daily_loss_pct/100:
            raise RuntimeError('Límite diario guardado en el algoritmo alcanzado.')
        if strategy.max_daily_gain_pct>0 and daily_delta>=float(record['baseline_equity'])*strategy.max_daily_gain_pct/100:
            raise RuntimeError('Objetivo diario guardado en el algoritmo alcanzado.')
        if strategy.max_account_loss_pct>0 and record['peak_equity']-equity>=record['peak_equity']*strategy.max_account_loss_pct/100:
            raise RuntimeError('Drawdown máximo guardado en el algoritmo alcanzado.')
        if strategy.max_account_gain_pct>0 and equity-record['initial_equity']>=record['initial_equity']*strategy.max_account_gain_pct/100:
            raise RuntimeError('Objetivo total guardado en el algoritmo alcanzado.')
        if strategy.max_daily_trades>0 and record.get('daily_entries',0)>=strategy.max_daily_trades:
            return
        if float(record['baseline_equity'])-float(health['equity'])>=record['max_daily_loss_usd']:
            raise RuntimeError('Límite de pérdida diaria MFP alcanzado.')
        policy=health.get('policy') or {}
        progress=CopierProgress(phase='funded_cycle' if policy.get('stage')=='funded' else 'exam')
        rules=FundedRulesGuardian().evaluate(cfg,progress,policy=policy)
        if not rules['allowed']:
            raise RuntimeError(' · '.join(rules['blocks']))
        if await connector.get_open_prop_position(cfg):
            raise RuntimeError('Hay una posición externa en este mercado. No se mezcla ni se cierra.')
        strategy=Strategy.from_dict(record['strategy'])
        market=await connector.resolve_market(cfg)
        price=await connector.get_live_quote_price(cfg,market)
        if price<=0:
            raise RuntimeError('No hay cotización ejecutable MFP.')
        stop=analysis['atr']*strategy.sl_atr
        take=analysis['atr']*strategy.tp_atr
        if strategy.exit_mode=='PIPS_FIXED':
            from backend.data_manager import ALL_SYMBOLS
            pip=ALL_SYMBOLS[strategy.symbol]['pip_size'];stop=pip*strategy.sl_pips;take=pip*strategy.tp_pips
        elif strategy.exit_mode=='PCT_EXIT':
            stop=price*strategy.sl_pct/100;take=price*strategy.tp_pct/100
        if strategy.fixed_rr>0:
            take=stop*strategy.fixed_rr
        if strategy.reward_risk_ratio>0:
            take=max(take,stop*strategy.reward_risk_ratio)
        if stop<=0 or take<=0:
            raise RuntimeError('Distancias de protección inválidas.')
        saved_risk=float(health['equity'])*strategy.risk_per_trade_pct/100 if strategy.sizing_mode=='FIXED_RISK' else strategy.fixed_cash_risk
        risk=min(record['risk_usd'],saved_risk*strategy.risk_multiplier)
        notional=min(record['max_notional_usd'],risk/stop*price)
        client_id='stxa-'+uuid.uuid4().hex[:20]
        record['daily_entries']=record.get('daily_entries',0)+1
        record['journal']={'client_order_id':client_id,'bar':bar,'stage':'placing','at':time.time()}
        self.save()
        result=await connector.open_prop_order(cfg,'buy' if analysis['buy'] else 'sell',notional,stop,
            client_order_id=client_id,take_profit_distance=take)
        record['position']=result
        record['journal']={}
        self.save()

    async def reconcile(self,key):
        record=self.get(key)
        record['enabled']=False
        cfg,_,connector=self.resources(record)
        journal=record.get('journal') or {}
        if journal.get('stage')=='closing':
            pos=await connector.get_position(cfg,journal['position_id'])
            if pos.get('status')!='closed':
                raise RuntimeError('La posición aún está abierta; revisa el cierre en MFP.')
        elif journal:
            result=await connector._request('GET',connector._base_url(cfg.mfp_api_key)+'/orders',api_key=cfg.mfp_api_key,
                params={'account_id':cfg.mfp_account_id,'client_order_id':journal['client_order_id']})
            orders=result.get('data')
            if not isinstance(orders,list) or len(orders)!=1:
                raise RuntimeError('El servidor aún no confirma la orden; conserva el bloqueo.')
            order=orders[0]
            if order.get('status')=='filled':
                pid=order.get('target_position_id')
                if not pid:
                    raise RuntimeError('Orden ejecutada sin ID de posición verificable. Revisa la plataforma antes de continuar.')
                pos=await connector.get_position(cfg,pid)
                if pos.get('status')=='open':
                    record['position']={'position_id':pid,'ref':order['id']}
            elif order.get('status') not in ('rejected','canceled','cancelled'):
                raise RuntimeError('La orden no alcanzó un estado terminal.')
        record['journal']={}
        record['error']=''
        self.save()
        return record

    async def tick(self):
        for record in list(self.records.values()):
            if not record['enabled'] and not record.get('position'):
                continue
            try:
                await self.cycle(record)
            except Exception as exc:
                record['enabled']=False
                cfg=self.config(record)
                record['error']=str(exc).replace(cfg.mfp_api_key,'[oculta]') if cfg.mfp_api_key else str(exc)
                self.save()

    async def close(self):
        for feed in self.feeds.values():
            await feed.close()
        for connector in self.connectors.values():
            await connector.disconnect()
