"""Exercise the real local generation API; never calls account/execution routes."""
import json
import time
from pathlib import Path
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parent/'discovery_visibility_2026-12-03'
BASE='http://127.0.0.1:8000'


def api(path,body=None):
    request=Request(BASE+path,data=None if body is None else json.dumps(body).encode(),
        headers={'Content-Type':'application/json'},method='GET' if body is None else 'POST')
    return json.load(urlopen(request,timeout=20))


def main():
    ROOT.mkdir(exist_ok=True)
    for _ in range(45):
        try:
            state=api('/api/status')
            if 'research_count' in state:break
        except Exception:pass
        time.sleep(1)
    assert not state['is_running'] and not state['candidates_count'] and not state['research_count'],'No se reemplaza trabajo existente.'
    config=dict(symbols=['NASDAQ','XAGUSD','USDCAD'],timeframes=['4h'],search_mode='genetic',
        start_date='2016-12-03',end_date='2026-12-02',infinite_mode=False,generations=24,population_size=48,
        min_dsr=.5,risk_per_trade_pct=.5,max_candidates=12,validate_during_exploration=False,
        enabled_indicators=['EMA','SMA','RSI','MACD','ATR','ADX','BOLLINGER','CCI','STOCHASTIC'],
        averaging_config={'enabled':False},parallel_workers=0)
    (ROOT/'api_config.json').write_text(json.dumps(config,indent=2),encoding='utf-8')
    api('/api/start-exploration',config)
    started=time.monotonic()
    while True:
        state=api('/api/status')
        print(json.dumps({k:state.get(k) for k in ('tested_count','unique_tested_count','research_count','candidates_count','is_running')}),flush=True)
        if state.get('discovered_count',0)>0 or not state['is_running'] or time.monotonic()-started>480:break
        time.sleep(3)
    if state['is_running']:api('/api/stop-exploration',{})
    for _ in range(90):
        state=api('/api/status')
        if not state['is_running']:break
        time.sleep(1)
    assert not state['is_running'],'La detención no terminó.'
    rows=api('/api/candidates?include_research=true');approved=api('/api/candidates')
    assert rows,'La prueba no produjo descubrimientos que cumplan los filtros básicos.'
    assert len(rows)==state['discovered_count']
    assert len(approved)==state['candidates_count']
    selected=next((c for c in rows if c.get('passed_filters') is False),rows[0])
    key=selected['strategy']['id'];detail=api('/api/candidate/'+key)
    trades=[];offset=0
    while True:
        page=api(f'/api/candidate/{key}/trades?offset={offset}&limit=500')
        assert page['complete'];trades.extend(page['trades'])
        if len(trades)>=page['total']:break
        offset+=500
    assert len(trades)==detail['metrics']['total_trades']
    assert detail['equity_curve']
    if selected.get('passed_filters') is False:
        assert key not in {c['strategy']['id'] for c in approved}
        assert set(detail['metrics']['filter_failures'])=={'DSR'}
    summary=dict(tested=state['tested_count'],unique_hypotheses=state['unique_tested_count'],
        research=state['research_count'],approved=state['candidates_count'],visible_cards=len(rows),
        detail_id=key,detail_status=detail.get('discovery_status'),complete_trades=len(trades),
        equity_points=len(detail['equity_curve']),metrics=detail['metrics'],audit=detail['audit'],
        browser_visually_verified=False,local_api_verified=True)
    (ROOT/'visible_candidates.json').write_text(json.dumps(rows,indent=2,ensure_ascii=False),encoding='utf-8')
    (ROOT/'selected_candidate.json').write_text(json.dumps(detail,indent=2,ensure_ascii=False),encoding='utf-8')
    (ROOT/'verified.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding='utf-8')
    print('VERIFIED',json.dumps(summary,ensure_ascii=True)[:2200],flush=True)


if __name__=='__main__':main()
