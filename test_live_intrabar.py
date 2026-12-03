"""Live forming-candle decisions using fake MT5; never submits real orders."""
import time
import pytest
from backend import copy_trading as store
from backend.mt5_worker import MT5Worker, MarketDataUnavailable
from backend.strategy import Condition
from test_copy_trading import account, deployment, isolated_store
from test_mt5_execution_semantics import Broker, strategy


class FormingBroker(Broker):
    live_price = 1.09
    stale = False

    def copy_rates_from_pos(self, symbol, tf, start, count):
        rows = super().copy_rates_from_pos(symbol, tf, start, count)
        if start == 0:
            rows['time'] += tf * 60
            rows[-1]['open'] = 1.09
            rows[-1]['high'] = max(1.091, self.live_price)
            rows[-1]['low'] = min(1.089, self.live_price)
            rows[-1]['close'] = self.live_price
            if self.stale: rows['time'] -= tf * 60
        return rows


def setup_worker(confirm=False):
    broker = FormingBroker()
    worker = MT5Worker(broker, account())
    d = deployment()
    d['confirm_bar_close'] = confirm
    store.put('deployment', d['id'], d)
    s = strategy()
    s.buy_conditions = [Condition('PRICE', {}, 'GREATER_THAN', target_value=1.10)]
    return broker, worker, d, {'strategy':s.to_dict(), 'weight':1}, worker.local_state(d)


def test_false_signal_does_not_consume_forming_bar_and_restart_cannot_duplicate():
    broker, worker, d, item, runtime = setup_worker()
    worker.algorithm(d, runtime, item, 0, True)
    assert not broker.sent
    broker.live_price = 1.11
    worker.algorithm(d, runtime, item, 0, True)
    assert len(broker.sent) == 1
    evaluation = store.get('evaluation', d['id']+':0')
    assert evaluation['status'] == 'EXECUTED'
    assert evaluation['signal_timing'] == 'live_intrabar_poll'
    assert evaluation['backtest_execution_match'] is False
    assert evaluation['forming_bar'] > evaluation['last_closed_bar']
    # Even after the position closes, a recovered worker cannot enter twice.
    broker.opened = []
    broker.live_price = 1.09
    worker.algorithm(d, worker.local_state(d), item, 0, True)
    broker.live_price = 1.11
    worker.algorithm(d, worker.local_state(d), item, 0, True)
    assert len(broker.sent) == 1


def test_confirmed_mode_ignores_forming_signal():
    broker, worker, d, item, runtime = setup_worker(confirm=True)
    broker.live_price = 1.11
    worker.algorithm(d, runtime, item, 0, True)
    assert not broker.sent
    evaluation = store.get('evaluation', d['id']+':0')
    assert evaluation['signal_timing'] == 'bar_close_next_open'
    assert evaluation['backtest_execution_match'] is True


def test_stale_forming_bar_does_not_trade():
    broker, worker, d, item, runtime = setup_worker()
    broker.live_price = 1.11
    broker.stale = True
    with pytest.raises(MarketDataUnavailable, match='intervalo actual'):
        worker.algorithm(d, runtime, item, 0, True)
    assert not broker.sent


def test_paused_evaluation_does_not_consume_a_future_entry():
    broker, worker, d, item, runtime = setup_worker()
    broker.live_price = 1.11
    worker.algorithm(d, runtime, item, 0, False)
    assert not broker.sent
    worker.algorithm(d, runtime, item, 0, True)
    assert len(broker.sent) == 1


@pytest.mark.parametrize('entry', ['LIMIT', 'STOP'])
def test_intrabar_pending_expiration_is_current_bar_end(entry):
    broker, worker, d, item, runtime = setup_worker()
    item['strategy']['entry_order_type'] = entry
    broker.live_price = 1.11
    worker.algorithm(d, runtime, item, 0, True)
    assert len(broker.pending) == 1
    assert broker.sent[0]['expiration'] == (int(time.time()) // 1800 + 1) * 1800
    worker.algorithm(d, runtime, item, 0, True)
    assert len(broker.sent) == 1
