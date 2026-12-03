"""Plot the recorded before/after evidence without rerunning either model."""
from pathlib import Path
import json
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parent/'veracity_2026-12-03'


def main():
    original=pd.read_csv(ROOT/'independent_full_curve.csv',parse_dates=['time'])
    corrected=pd.read_csv(ROOT/'corrected_full_curve.csv',parse_dates=['time'])
    a=json.loads((ROOT/'independent_audit.json').read_text(encoding='utf-8'))
    b=json.loads((ROOT/'corrected_audit.json').read_text(encoding='utf-8'))
    fig,ax=plt.subplots(figsize=(12,5.4))
    fig.patch.set_facecolor('#11140f');ax.set_facecolor('#191d16')
    ax.plot(original.time,original.equity,color='#c5a66c',linewidth=1,label=f"Simulador anterior: {a['displayed_metrics']['total_return_pct']:+.2f}%")
    ax.plot(corrected.time,corrected.equity,color='#e48077',linewidth=1,label=f"Simulador corregido: {b['displayed_metrics']['total_return_pct']:+.2f}%")
    ax.axhline(10000,color='#858c7d',linewidth=.8,linestyle='--')
    ax.set_title('Mismo algoritmo, mismo histórico, mismos costes · EURUSD H1',color='#ece8dc',pad=16)
    ax.set_ylabel('Equity simulada (USD)',color='#ece8dc');ax.tick_params(colors='#c3c8bc')
    for spine in ax.spines.values():spine.set_color('#414a39')
    ax.grid(alpha=.12,color='#b3bca8');ax.legend(facecolor='#191d16',labelcolor='#ece8dc',edgecolor='#414a39')
    fig.text(.07,.015,'2016–2026 · Reconstrucción independiente sobre OHLC. No es una prueba de ejecución en MT5.',color='#b0b8a5',fontsize=9)
    fig.tight_layout(rect=(0,.035,1,1));fig.savefig(ROOT/'comparison.png',dpi=170);plt.close(fig)


if __name__=='__main__':main()
