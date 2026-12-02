"""Shared signal timing: completed bar -> first available quote of the next bar."""
import numpy as np
import pandas as pd

TF_SECONDS = {'15m':900,'30m':1800, '1h':3600, '4h':14400, '1d':86400}
TIMING = 'bar_close_next_open'


def align_higher_signals(index, timeframe, higher_index, higher_timeframe, buys, sells):
    if timeframe not in TF_SECONDS or higher_timeframe not in TF_SECONDS:
        raise ValueError('Unsupported decision timeframe')
    # At the close of each decision bar, every HTF bar closing no later is known.
    decision = index + pd.Timedelta(seconds=TF_SECONDS[timeframe])
    closed = higher_index + pd.Timedelta(seconds=TF_SECONDS[higher_timeframe])
    pos = closed.searchsorted(decision, side='right') - 1
    valid = pos >= 0
    safe = np.maximum(pos, 0)
    return np.where(valid, buys[safe], False), np.where(valid, sells[safe], False)
