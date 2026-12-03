"""Isolated, read-only terminal check. Never runs the execution cycle."""
import json
import sys
import time


def inspect_terminal(mt5, account):
    from backend.mt5_worker import MT5Worker
    try:
        if not mt5.initialize(account['terminal_path'], timeout=10000):
            raise RuntimeError(f'No se pudo conectar a MT5: {mt5.last_error()}')
        worker = MT5Worker(mt5, account)
        info, _ = worker.verify()
        positions = worker.positions()
        orders = mt5.orders_get()
        if orders is None:
            raise RuntimeError('No se pudieron consultar las órdenes del terminal')
        from backend.account_metrics import collect_account_metrics
        return dict(at=time.time(), verified_demo=True,performance=collect_account_metrics(mt5,info,positions), login=info.login,
                    server=info.server, balance=info.balance, equity=info.equity,
                    currency=info.currency,
                    positions=[{k: getattr(p, k) for k in
                                ('ticket', 'symbol', 'type', 'volume', 'price_open',
                                 'sl', 'tp', 'magic', 'comment', 'time')} |
                               {'identifier':getattr(p, 'identifier', p.ticket),
                                'source_order':getattr(p, 'identifier', p.ticket)} for p in positions],
                    orders=[o._asdict() if hasattr(o, '_asdict') else vars(o) for o in orders],
                    connection_check=True)
    finally:
        mt5.shutdown()


if __name__ == '__main__':
    try:
        import MetaTrader5 as mt5
        result = inspect_terminal(mt5, json.loads(sys.stdin.read()))
    except Exception as error:
        result = dict(at=0, verified_demo=False, positions=[], error=str(error))
    print(json.dumps(result))
