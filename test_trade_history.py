import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from backend.backtester import Backtester
from backend.genetic_engine import GeneticEngine
from backend.trade_history import ledger,page,csv_text
from backend.portfolio import StrategyRecord
from backend.cloud.job_runner import compact
from test_motor_v2_upgrades import _make_ohlcv,_sample_strategy
from test_cloud_security import cloud,session


@pytest.fixture
def generated():
    strategy=_sample_strategy('PIPS_FIXED')
    strategy.sl_pips=3;strategy.tp_pips=3;strategy.max_account_loss_pct=0
    strategy.max_daily_loss_pct=0;strategy.max_weekly_loss_pct=0;strategy.max_monthly_loss_pct=0
    strategy.max_daily_trades=20;strategy.sizing_mode='FIXED_LOT';strategy.fixed_lot=.01
    frame=_make_ohlcv(3000);frame.index=frame.index.tz_localize('UTC')
    frame.attrs['data_source']='stratix_package';frame.attrs['dataset']=dict(revision='frozen-test-revision')
    result=Backtester().run_backtest(strategy,frame)
    assert len(result.trades)>50
    engine=GeneticEngine()
    engine._ingest_result(strategy,result,result.metrics,True,'tn_score',20,1,0,1,df=frame)
    return engine.get_candidates()[0],frame


def test_acceptance_preserves_all_original_trades_and_closed_bar_evidence(generated):
    candidate,frame=generated
    assert len(candidate['trades'])==candidate['metrics']['total_trades']>50
    assert len(candidate['trades_sample'])==15
    assert candidate['trades_complete'] and candidate['audit']['data']['revision']=='frozen-test-revision'
    for trade in candidate['trades']:
        assert trade['entry_signal_verified'] is True
        assert frame.index.get_loc(trade['signal_bar_time'])==frame.index.get_loc(trade['entry_time'])-1
        assert trade['time_precision']=='bar_only'


def test_all_pages_and_csv_retain_last_trade_and_persist_after_restart(generated,tmp_path,monkeypatch):
    from backend import portfolio
    candidate,_=generated;monkeypatch.setattr(portfolio,'STRATEGY_DIR',tmp_path)
    StrategyRecord(candidate).save();saved=StrategyRecord.load(candidate['strategy']['id']).data
    records=[]
    for offset in range(0,len(saved['trades']),17):records+=page(saved,offset,17)['trades']
    assert records==candidate['trades']
    rows=list(csv.DictReader(io.StringIO(csv_text(saved).lstrip('\ufeff'))))
    assert len(rows)==len(records) and int(rows[-1]['trade_num'])==records[-1]['trade_num']


def test_old_sample_cannot_claim_completeness_or_export_as_full():
    old=dict(metrics=dict(total_trades=200),trades_sample=[dict(trade_num=i) for i in range(15)])
    assert not ledger(old)['complete'] and ledger(old)['expected']==200
    with pytest.raises(ValueError):csv_text(old)
    assert not ledger(dict(trades=None,trades_sample=None,metrics={}))['complete']


def test_local_detail_does_not_silently_recompute_old_results(tmp_path,monkeypatch):
    from backend import api,portfolio
    monkeypatch.setattr(portfolio,'STRATEGY_DIR',tmp_path)
    strategy=_sample_strategy()
    old=dict(strategy=strategy.to_dict(),metrics=dict(total_trades=200),trades_sample=[dict(trade_num=1)])
    StrategyRecord(old).save()
    monkeypatch.setattr(api.backtester,'run_backtest',lambda *a,**k:pytest.fail('silent recalculation'))
    response=TestClient(api.app).get(f'/api/candidate/{strategy.id}/trades')
    assert response.status_code==200 and response.json()['complete'] is False
    assert TestClient(api.app).get(f'/api/candidate/{strategy.id}/trades.csv').status_code==409


def test_cloud_ledger_survives_compaction_and_is_private_to_its_owner(cloud,generated):
    app,users,settings=cloud;candidate,_=generated;alice=users[1];owner=session(app)
    job=app.state.queue.submit(alice['id'],'generation',{'config':{}})
    job_root=settings.data_dir/'users'/alice['id']/'jobs'/job['id'];job_root.mkdir(parents=True)
    value=compact(candidate,job_root)
    assert 'trades' not in value and value['trade_history_available']
    with app.state.db.connect(write=True) as conn:
        conn.execute('UPDATE jobs SET result=? WHERE id=?',(json.dumps(dict(candidates=[value])),job['id']))
    url=f"/api/cloud/jobs/{job['id']}/candidates/{candidate['strategy']['id']}/trades"
    response=owner.get(url,params=dict(offset=50,limit=17))
    assert response.status_code==200,response.text
    assert response.json()['trades']==candidate['trades'][50:67]
    assert response.json()['complete']
    assert session(app,'Bob').get(url).status_code==404
    csv_response=owner.get(url,params=dict(download=True))
    assert len(list(csv.DictReader(io.StringIO(csv_response.text.lstrip('\ufeff')))))==len(candidate['trades'])
    assert owner.get('/trade-ledger.js').status_code==owner.get('/trade-ledger.css').status_code==200
    assert owner.post('/api/cloud/strategies/save',json=dict(job_id=job['id'],strategy_id=candidate['strategy']['id'],folder='Test')).status_code==200
    with app.state.db.connect(write=True) as conn:
        conn.execute('UPDATE jobs SET result=? WHERE id=?',(json.dumps(dict(candidates=[])),job['id']))
    assert owner.get(url).json()['complete']  # A saved algorithm keeps its evidence after leaving the live Top N.


def test_explicit_replay_does_not_replace_original_results(generated,tmp_path,monkeypatch):
    from backend import api,portfolio
    candidate,frame=generated;monkeypatch.setattr(portfolio,'STRATEGY_DIR',tmp_path)
    StrategyRecord(candidate).save();path=next(tmp_path.glob('**/*.json'));before=path.read_bytes()
    monkeypatch.setattr(api.data_manager,'load_data',lambda *a,**k:frame)
    response=TestClient(api.app).post(f"/api/candidate/{candidate['strategy']['id']}/trade-replay")
    assert response.status_code==200,response.text
    value=response.json()
    assert value['origin']=='recalculated' and value['original_settings_known']
    assert value['trades']==candidate['trades']
    assert path.read_bytes()==before
