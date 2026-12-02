import time

import numpy as np
import pandas as pd
import pytest

from backend.cloud.app import create_app
from backend.cloud.settings import Settings
from backend.cloud.worker import Worker
from backend.market_package import MarketPackage
from test_cloud_security import PASSWORD,session


@pytest.mark.parametrize('timeframe',['1h','15m'])
def test_worker_generates_in_a_separate_process_and_keeps_results_after_browser_logout(tmp_path,timeframe):
    settings=Settings('sqlite:///'+str(tmp_path/'cloud.db'),'worker-test-'+('b'*40),'http://testserver',tmp_path/'private',tmp_path/'history',False,max_job_seconds=120)
    app=create_app(settings)
    user=app.state.auth.create_user('Alice@example.com','Alice',PASSWORD,'user',False)
    index=pd.date_range('2020-01-01',periods=900,freq='15min' if timeframe=='15m' else 'h',tz='UTC')
    price=1.1+np.sin(np.arange(900)/10)*.01
    frame=pd.DataFrame({'Open':price,'High':price+.001,'Low':price-.001,'Close':price+.0001,'Volume':10},index=index)
    if timeframe=='15m':
        from backend.history_snapshot import publish_snapshot
        publish_snapshot(settings.history_dir/'forexsb'/'EURUSD',frame,None,
            dict(status='complete',source='forexsb',volume_kind='forexsb_provider_volume',missing_months=[]),
            index[-1]+pd.Timedelta(minutes=15),frames={'15m':frame})
    else:MarketPackage(settings.history_dir).publish('EURUSD',{'forexsb':frame},[])
    client=session(app)
    config=dict(symbol='EURUSD',timeframe=timeframe,infinite_mode=False,generations=1,population_size=4,
        enabled_indicators=['RSI','EMA'],min_indicators_per_strategy=2,max_indicators_per_strategy=2,
        enabled_entry_types=['MARKET'],enabled_exit_modes=['ATR_CLASSIC'],validate_during_exploration=False,
        min_win_rate=0,min_trades=1,min_sharpe=-100,min_profit_factor=0,min_dsr=0,min_net_profit_usd=-100000,
        max_drawdown=100,max_candidates=5,island_model=False)
    response=client.post('/api/cloud/generation',json={'config':config})
    assert response.status_code==200,response.text
    job=response.json();client.post('/api/auth/logout',json={});client.close()
    worker=Worker(settings);worker.tick()
    assert worker.running[job['id']]['process'].pid!=__import__('os').getpid()
    deadline=time.monotonic()+120
    try:
        while worker.running and time.monotonic()<deadline:
            time.sleep(.5);worker.tick()
        result=app.state.queue.get(user['id'],job['id'])
        assert result['state']=='SUCCEEDED',result
        assert result['result']['status']['tested_count']==4
        assert (settings.data_dir/'users'/user['id']/'jobs'/job['id']/'result.json').exists()
        assert all(c['strategy']['data_source']==('forexsb' if timeframe=='15m' else 'stratix_package') for c in result['result'].get('candidates',[]))
    finally:
        for entry in worker.running.values():entry['process'].kill()


def test_portfolio_worker_finishes_bounded_search_using_only_its_private_library(tmp_path):
    settings=Settings('sqlite:///'+str(tmp_path/'cloud.db'),'portfolio-test-'+('c'*40),'http://testserver',tmp_path/'private',tmp_path/'history',False,max_job_seconds=120)
    app=create_app(settings)
    user=app.state.auth.create_user('portfolio@example.com','Portfolio',PASSWORD,'user',False)
    strategies=[dict(strategy=dict(id=key,name=key,symbol=symbol,timeframe='1h'),
        metrics=dict(sharpe_ratio=1.5,total_return_usd=200,total_trades=100,win_rate_pct=55,max_drawdown_pct=2),
        equity_curve=[dict(time=f'2020-01-{day:02}',equity=10000+day*10) for day in range(1,20)])
        for key,symbol in [('first','EURUSD'),('second','GBPUSD')]]
    job=app.state.queue.submit(user['id'],'portfolio',dict(strategies=strategies,
        config=dict(min_strategies=2,max_strategies=2,min_diversification=0,min_sharpe=0)))
    worker=Worker(settings);worker.tick();deadline=time.monotonic()+100
    try:
        while worker.running and time.monotonic()<deadline:
            time.sleep(.5);worker.tick()
        result=app.state.queue.get(user['id'],job['id'])
        assert result['state']=='SUCCEEDED',result
        assert result['result']['status']['tested_count']==1
        assert result['result']['portfolios']
        directory=settings.data_dir/'users'/user['id']/'jobs'/job['id']/'private'/'saved_strategies'
        assert {p.stem for p in directory.glob('**/*.json') if not p.name.endswith('.backup.json')}=={'first','second'}
    finally:
        for entry in worker.running.values():entry['process'].kill()
