"""Controlled local search experiments; no saved algorithms or account routes."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reports import investigate_approvals as research
from backend.genetic_engine import GeneticEngine

OUT=Path(__file__).parent/'strategyquant_review_2026-12-03'
OUT.mkdir(exist_ok=True)

class ActivitySelection(GeneticEngine):
    @staticmethod
    def classification_distance(metrics,config):
        # Experiment only: activity protects against idle zero-DD elites;
        # final filters, including DSR, are still enforced unchanged.
        return max(0.,(5-float(metrics.get('total_trades',0)))/5)

if __name__=='__main__':
    research.OUT=OUT
    config=dict(start_date='2024-08-10',end_date='2026-08-11',
        enabled_indicators=['EMA','SMA','RSI','BOLLINGER'],enabled_entry_types=['MARKET'],
        enabled_exit_modes=['ATR_CLASSIC','TRAILING_ATR','BREAKEVEN'],max_candidates=20)
    research.run('classification_parents',['XAUUSD'],['1h','1d'],'genetic',761,config)
    research.GeneticEngine=ActivitySelection
    research.run('activity_parents',['XAUUSD'],['1h','1d'],'genetic',761,config)
    research.run('activity_calmar_atr',['XAUUSD'],['1h','1d'],'genetic',761,
        dict(config,objective='calmar',enabled_exit_modes=['ATR_CLASSIC']))
