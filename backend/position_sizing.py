"""Destination-aware position sizing. Portfolio weights allocate money, never contracts."""
import math
from typing import Literal
from pydantic import BaseModel, Field


class PreflightRejected(RuntimeError):
    """Order preparation failed before any mutation was sent."""


class PositionSizing(BaseModel):
    mode: Literal['ORIGINAL','RISK_PERCENT','RISK_USD','FIXED_LOTS','FIXED_CONTRACTS','FIXED_UNITS','NOTIONAL_USD','INSTITUTIONAL']='ORIGINAL'
    value: float=Field(default=1,gt=0,le=10000000,allow_inf_nan=False)
    max_risk_percent: float=Field(default=5,gt=0,le=5,allow_inf_nan=False)
    daily_loss_percent: float=Field(default=2,gt=0,le=20,allow_inf_nan=False)
    max_trade_fraction: float=Field(default=.5,gt=0,le=1,allow_inf_nan=False)

    def for_platform(self,platform):
        allowed={'MT5':{'FIXED_LOTS'},'NT8':{'FIXED_CONTRACTS'},'MFP':{'FIXED_UNITS'}}
        if self.mode not in {'ORIGINAL','RISK_PERCENT','RISK_USD','NOTIONAL_USD','INSTITUTIONAL'}|allowed[platform]:
            raise ValueError('La unidad elegida no corresponde a '+platform)
        if self.mode=='FIXED_CONTRACTS' and (self.value!=int(self.value) or self.value>100):
            raise ValueError('NinjaTrader requiere contratos enteros, hasta 100 por instrumento.')
        if self.mode=='FIXED_LOTS' and self.value>100:
            raise ValueError('Máximo 100 lotes por entrada.')
        if self.mode=='RISK_PERCENT' and self.value>self.max_risk_percent:
            raise ValueError('El riesgo elegido supera el máximo por operación.')
        return self


def weights_normalized(weights):
    values=[float(w) for w in weights]
    if not values or any(not math.isfinite(w) or w<=0 for w in values):
        raise ValueError('Todos los pesos deben ser positivos y finitos.')
    total=sum(values)
    return [w/total for w in values]


def trading_day():
    import datetime
    from zoneinfo import ZoneInfo
    now=datetime.datetime.now(ZoneInfo('America/New_York'))
    return now.date().isoformat(),int(now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp())


def daily_envelope(state,policy,equity,weight,pnl):
    p=PositionSizing.model_validate(policy)
    day,_=trading_day()
    if state.get('day')!=day:
        state.clear();state.update(day=day,nav=equity)
    if not math.isfinite(pnl):raise ValueError('PnL institucional no verificable.')
    return state['nav'],max(0,state['nav']*p.daily_loss_percent/100*weight+min(0,pnl))


def resolve_sizing(policy,platform,strategy,equity,weight=1,portfolio_risk=None,remaining=None,day_nav=None):
    p=PositionSizing.model_validate(policy or {}).for_platform(platform)
    if not math.isfinite(equity) or equity<=0 or not 0<weight<=1:
        raise ValueError('Capital o peso de asignación inválido.')
    ceiling=equity*p.max_risk_percent/100*weight
    mode=p.mode;value=p.value
    if mode=='ORIGINAL':
        if portfolio_risk is not None:
            mode='RISK_PERCENT';value=portfolio_risk
        else:
            original=strategy['sizing_mode']
            if original=='FIXED_RISK':mode='RISK_PERCENT';value=strategy['risk_per_trade_pct']*strategy.get('risk_multiplier',1)
            elif original=='FIXED_CASH':mode='RISK_USD';value=strategy['fixed_cash_risk']*strategy.get('risk_multiplier',1)
            elif original=='FIXED_LOT' and platform=='MT5':mode='FIXED_LOTS';value=strategy['fixed_lot']
            else:raise ValueError('El tamaño original no tiene equivalencia en este destino; elige un modo explícito.')
    kind='risk';amount=0
    if mode=='RISK_PERCENT':amount=equity*value/100*weight
    elif mode=='RISK_USD':amount=value*weight
    elif mode=='NOTIONAL_USD':kind='notional';amount=value*weight
    elif mode in ('FIXED_LOTS','FIXED_CONTRACTS','FIXED_UNITS'):
        kind='units';amount=value  # weights cap risk, not fractional native units
    elif mode=='INSTITUTIONAL':
        if remaining is None or day_nav is None:
            raise ValueError('Falta verificar el presupuesto diario institucional.')
        envelope=day_nav*p.daily_loss_percent/100*weight
        amount=min(envelope*p.max_trade_fraction,max(0,remaining),ceiling)
        ceiling=min(ceiling,max(0,remaining))
    if kind=='risk':
        if not math.isfinite(amount) or amount<=0 or amount>ceiling+1e-8:
            raise ValueError('El riesgo calculado excede el límite o no queda presupuesto.')
        ceiling=amount
    return dict(kind=kind,amount=amount,max_risk=ceiling,mode=mode,weight=weight)


def quantity(plan,loss_per_unit,notional_per_unit,step,minimum,maximum):
    from decimal import Decimal,ROUND_FLOOR
    if any(not math.isfinite(x) or x<=0 for x in (loss_per_unit,step,minimum,maximum)):
        raise ValueError('Especificaciones de riesgo/unidad incompletas.')
    if plan['kind']=='risk':raw=plan['amount']/loss_per_unit
    elif plan['kind']=='units':raw=plan['amount']
    else:
        if not notional_per_unit or not math.isfinite(notional_per_unit) or notional_per_unit<=0:
            raise ValueError('El conector no pudo verificar el valor nocional USD por unidad.')
        raw=plan['amount']/notional_per_unit
    result=float((Decimal(str(min(raw,maximum)))/Decimal(str(step))).to_integral_value(rounding=ROUND_FLOOR)*Decimal(str(step)))
    if result<minimum:raise ValueError('El tamaño permitido no alcanza el mínimo; no se aumenta automáticamente.')
    if result*loss_per_unit>plan['max_risk']+1e-8:
        raise ValueError('El tamaño fijo excede el riesgo máximo de esta asignación.')
    return result
