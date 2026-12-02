"""One isolated, declarative laboratory computation. Never imports broker routes."""
import json
import os
import sys
import time
from pathlib import Path


def atomic(path,value):
    path=Path(path);temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value,allow_nan=False,default=str),encoding='utf-8');temporary.replace(path)


def compact(candidate,root=None):
    value=dict(candidate)
    curve=value.get('equity_curve',[])
    if len(curve)>400:
        value['equity_curve']=curve[::max(1,len(curve)//399)]+[curve[-1]]
        value['display_curve_sampled']=True
    if root is not None and 'trades' in value:
        import hashlib
        from backend.trade_history import ledger
        directory=Path(root)/'trades';directory.mkdir(exist_ok=True)
        path=directory/(hashlib.sha256(value['strategy']['id'].encode()).hexdigest()+'.json')
        if not path.exists():atomic(path,ledger(value))
        value['trade_history_available']=True
    value.pop('trades',None)
    return value


def run(directory):
    root=Path(directory).resolve()
    payload=json.loads((root/'input.json').read_text(encoding='utf-8'))
    # Private files go to this job, while market data is deliberately shared.
    os.environ['STRATIX_DATA_DIR']=str(root/'private')
    if payload['kind']=='generation':
        from backend.historical_data import historical_archive
        cfg=payload['data']['config']
        for symbol in cfg.get('symbols') or [cfg['symbol']]:
            for timeframe in cfg.get('timeframes') or [cfg['timeframe']]:
                source=('intraday_bitstamp' if symbol=='BTCUSD' else 'forexsb') if timeframe in ('15m','30m') else 'stratix_package'
                meta=historical_archive.metadata(symbol,source)
                if not meta or meta.get('status')!='complete' or timeframe not in meta.get('timeframes',{}):
                    raise ValueError(f'HISTORICAL_PACKAGE_REQUIRED: {symbol}/{timeframe}')
        from backend.genetic_engine import GeneticEngine
        engine=GeneticEngine();engine.start_exploration(payload['data']['config'])
        last=0
        while engine.is_running:
            if (root/'STOP').exists():engine.stop_exploration()
            if time.monotonic()-last>=2:
                atomic(root/'progress.json',dict(status=engine.get_status(),candidates=[compact(c,root) for c in engine.get_candidates()],neural=engine.get_neural_tree()))
                last=time.monotonic()
            time.sleep(.25)
        atomic(root/'result.json',dict(status=engine.get_status(),candidates=[compact(c,root) for c in engine.get_candidates()],neural=engine.get_neural_tree()))
        if any('Error en la exploración:' in str(line) for line in engine.log_messages):raise RuntimeError('GENERATION_FAILED')
    elif payload['kind']=='retest':
        from backend.validation import ValidationSuite
        result=[];errors=[];targets=payload['data']['strategies']
        for index,strategy in enumerate(targets):
            if (root/'STOP').exists():break
            try:result.append(ValidationSuite().run_full_retest(strategy))
            except Exception as exc:errors.append(dict(strategy_id=strategy['strategy']['id'],error=str(exc)[:300]))
            atomic(root/'progress.json',dict(completed=index+1,total=len(targets),results=result,errors=errors))
        atomic(root/'result.json',dict(results=result,errors=errors))
        if errors and not result:raise RuntimeError('RETEST_FAILED')
    elif payload['kind']=='portfolio':
        from backend.portfolio import StrategyRecord
        from backend.portfolio_engine import PortfolioEngine
        for strategy in payload['data']['strategies']:StrategyRecord(strategy).save()
        engine=PortfolioEngine();engine.start_exploration(payload['data']['config'])
        deadline=time.monotonic()+60
        while engine.is_running:
            if (root/'STOP').exists() or time.monotonic()>=deadline or engine.get_status()['generation_step']>=100:
                engine.stop_exploration()
            atomic(root/'progress.json',dict(status=engine.get_status(),portfolios=engine.get_top_portfolios()))
            time.sleep(2)
        atomic(root/'result.json',dict(status=engine.get_status(),portfolios=engine.get_top_portfolios()))
        if engine.get_status()['tested_count']==0 and not (root/'STOP').exists():raise RuntimeError('PORTFOLIO_SEARCH_FAILED')
    else:raise ValueError('Trabajo no permitido')


if __name__=='__main__':
    try:run(sys.argv[1])
    except Exception as exc:
        # No credentials or environment are logged into a user's result.
        atomic(Path(sys.argv[1])/'failure.json',{'error':type(exc).__name__})
        raise SystemExit(1)
