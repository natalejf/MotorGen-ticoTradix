"""Standalone entry point for the same daily OHLCV maintenance used by Stratix."""
from backend.history_maintenance import DailyHistory


def job_update_data():
    return DailyHistory().run()


def run_scheduler():
    print('Stratix: actualización diaria OHLCV a las 03:00 UTC; M15/M30/H1/H4/D1.',flush=True)
    DailyHistory().loop()


if __name__=='__main__':
    run_scheduler()
