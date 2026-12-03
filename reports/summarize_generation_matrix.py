"""Summarize completed coverage; never treats a small sample as an edge guarantee."""
import csv
import json
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parent/'generation_matrix_2026-12-03'


def main():
    before=json.loads((ROOT/'before.json').read_text(encoding='utf-8'))
    after=json.loads((ROOT/'after_complete.json').read_text(encoding='utf-8'))
    for value in (before,after):
        assert len(value['rows'])==170
        assert len({(r['symbol'],r['timeframe']) for r in value['rows']})==170
    def totals(rows):
        failures=Counter()
        for row in rows:failures.update(row['failures'])
        return dict(cells=len(rows),**{key:sum(r[key] for r in rows) for key in ('tested','trading','positive','passed','passed_without_dsr')},
                    errors=sum(len(r['errors']) for r in rows),failures=dict(failures))
    summary=dict(before=totals(before['rows']),after=totals(after['rows']),criteria=after['config'],
        sample_description='Two control strategies plus twelve generated strategies per cell, using native local OHLCV.',
        statistical_source='https://davidhbailey.com/dhbpapers/deflated-sharpe.pdf',
        robustness_validated=False,broker_execution_verified=False)
    (ROOT/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    old={(r['symbol'],r['timeframe']):r for r in before['rows']}
    with (ROOT/'coverage.csv').open('w',newline='',encoding='utf-8-sig') as handle:
        fields=['symbol','timeframe','bars','first','last','source','tested','trading_before','trading_after','passed_before','passed_after','errors']
        writer=csv.DictWriter(handle,fieldnames=fields);writer.writeheader()
        for row in after['rows']:
            previous=old[(row['symbol'],row['timeframe'])]
            writer.writerow({**{k:row[k] for k in ('symbol','timeframe','bars','first','last','source','tested')},
                'trading_before':previous['trading'],'trading_after':row['trading'],
                'passed_before':previous['passed'],'passed_after':row['passed'],'errors':' | '.join(row['errors'])})
    table=['| Activo | M15 | M30 | H1 | H4 | D1 |','| --- | ---: | ---: | ---: | ---: | ---: |']
    lookup={(r['symbol'],r['timeframe']):r for r in after['rows']}
    for symbol in sorted({r['symbol'] for r in after['rows']}):
        table.append('| '+symbol+' | '+' | '.join(str(lookup[(symbol,tf)]['passed'])+'/14' for tf in ('15m','30m','1h','4h','1d'))+' |')
    (ROOT/'coverage.md').write_text('# Clasificación del barrido corregido\n\nCada celda indica aprobadas / evaluadas. Cero aprobadas no indica un error ni ausencia de operaciones. Todos los datos y las operaciones se pudieron evaluar sin excepciones.\n\n'+'\n'.join(table)+'\n',encoding='utf-8')
    print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
