import json
from pathlib import Path

root=Path(__file__).parent/'approval_investigation_2026-12-03'
runs=[]
for path in sorted(root.glob('*.json')):
    row=json.loads(path.read_text(encoding='utf-8'))
    if 'status' in row:
        runs.append(dict(name=row['name'],seconds=row['seconds'],evaluations=row['status']['tested_count'],
            unique_hypotheses=row['status']['unique_tested_count'],approved=row['status']['candidates_count'],
            retained_research=row['status']['research_count'],observed_basic_metric_records=row['dsr_threshold_sensitivity']['0']))
bank=json.loads((root/'fixed_bank_filters.json').read_text())
summary=dict(runs=runs,evaluations=sum(r['evaluations'] for r in runs),
    fixed_bank=bank['strategies'],total_evaluations=sum(r['evaluations'] for r in runs)+bank['strategies'],
    approved_at_end=sum(r['approved'] for r in runs),
    fixed_bank_profiles={k:v['passed'] for k,v in bank['profiles'].items()},
    fixed_bank_no_winrate_no_dsr=sum(not(set(r['metrics']['filter_failures'])-{'Win rate','DSR'}) for r in bank['records']))
(root/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
table='\n'.join(f"| {r['name']} | {r['evaluations']} | {r['approved']} | {r['retained_research']} |" for r in runs)
text=f'''# Investigación de aprobaciones — 2026-12-03

Se ejecutaron {summary['evaluations']:,} backtests en búsquedas completas, más un banco fijo de {bank['strategies']} estrategias: **{summary['total_evaluations']:,} evaluaciones**. Se cubrieron EURUSD, GBPUSD, USDJPY, USDCAD, XAUUSD, XAGUSD, NASDAQ y SPXUSD, distribuidos entre M15, M30, H1, H4 y D1. No se afirma haber probado cada activo en cada temporalidad. Datos de 2016-12-03 a 2026-12-02, sujetos a disponibilidad de cada fuente. Búsquedas aisladas, sin cuentas ni órdenes.

## Resultado

**{summary['approved_at_end']} candidatos aprobados al finalizar las búsquedas con los filtros estándar**. El bloqueo no era solamente de presentación. La calidad de las estrategias encontradas no superó simultáneamente los criterios de admisión. No se redujeron los filtros de producción para fabricar aprobados.

| Prueba | Evaluaciones | Aprobados finales | En estudio retenidos |
|---|---:|---:|---:|
{table}

Cada búsqueda usa semilla declarada, 1680 evaluaciones, riesgo inicial 1%, capital 10.000 y costes normales del backtester. El modo genético usa 35 generaciones de 48 individuos. Los archivos JSON contienen configuraciones, estados, métricas y conteos. Los candidatos en estudio se limitan a 20 en estas pruebas: ese número no representa todos los resultados que superaron los filtros básicos.

## Errores corregidos

1. La selección Pareto podía conservar como élite una estrategia sin operaciones gracias a su drawdown cero y menor complejidad. Ahora la distancia a los filtros básicos precede al orden Pareto, tanto para élites como para torneos. DSR continúa como filtro de admisión, sin utilizar su referente cambiante para ordenar padres.
2. En evaluación con procesos, las métricas regresaban al controlador pero no se copiaban al cromosoma padre. Se asignan antes de la selección, evitando usar métricas heredadas o vacías.
3. Si faltaba el histórico de un par, el backtester podía usar el primer histórico disponible de otro par. Se eliminó esa sustitución en evaluación serial y workers; la búsqueda sólo genera pares cargados.
4. RSI devolvía 50 en una serie de sólo subidas, por convertir la división entre cero en un valor neutro. Ahora devuelve 100; las series descendentes dan 0 y las planas 50. Referencia: [cálculo de RSI explicado en MQL5](https://www.mql5.com/en/articles/12846).

## Comparación controlada

Forex H1, misma semilla 730, datos, presupuesto y filtros: los registros distintos por métricas que llegaron a cumplir filtros básicos aumentaron de 2 a 73 tras corregir la selección. El máximo Sharpe de los mejores registros pasó aproximadamente de 0,68 a 0,90; DSR siguió sin alcanzar 0,50. Esto mide mejora de búsqueda, no robustez ni rentabilidad futura.

Las sensibilidades de cada búsqueda registran clasificaciones observadas con el presupuesto de hipótesis indicado en cada registro; no equivalen a aprobados finales ni a un recuento exacto de genotipos. Las filas de la tabla usan el estado final real del motor. Se repitieron Forex y metales con la corrección final de RSI, identificadas con sufijo `_final`.

## Comparación de filtros sobre el mismo banco

450 estrategias aleatorias se backtestearon una sola vez en EURUSD, XAUUSD y NASDAQ, sobre las cinco temporalidades. Después se aplicaron ocho perfiles al mismo banco con el mismo presupuesto de pruebas:

```json
{json.dumps(summary['fixed_bank_profiles'],indent=2)}
```

En el perfil estándar, 449 de 450 fallaron Sharpe y las 450 fallaron DSR. Quitar únicamente DSR produjo cero aprobados, porque seguían fallando otros filtros. Quitar a la vez DSR y el mínimo de win rate dejaría {summary['fixed_bank_no_winrate_no_dsr']} resultados del banco; eso no demuestra significancia estadística. El perfil exploratorio sin DSR deja dos resultados; con DSR no deja ninguno. Estos perfiles son experimentos, no cambios en los valores predeterminados de la aplicación.

## DSR y transparencia

El cálculo se contrastó con la fórmula de [Bailey y López de Prado](https://davidhbailey.com/dhbpapers/deflated-sharpe.pdf). Un Sharpe superior al mínimo fijo 0,60 puede quedar por debajo del referente ajustado por las múltiples pruebas. Se añade a las métricas `dsr_benchmark_sharpe`, y la interfaz muestra ese referente para DSR 0,50. Más pruebas no aseguran más aprobados: también aumentan el ajuste estadístico. El conteo de hipótesis únicas es una aproximación conservadora al número independiente; no constituye una estimación completa de dependencia entre variantes genéticas.

Un control sintético deliberadamente favorable verifica el circuito completo: RSI, señales, backtest, DSR y admisión sí producen un aprobado. Ese control es sólo una prueba técnica y **no** se mezcla con datos históricos ni con los resultados de mercado anteriores.

## Validación y límites

113 pruebas Python y 18 pruebas Node pasaron. Se incluyeron pruebas del fallo Pareto, restricciones configurables, métricas de cromosomas devueltas por workers, prohibición de sustituir datos, referentes DSR, extremos RSI y aprobación del control sintético.

No se verificó ejecución real en MT5/Ninja ni rentabilidad futura. Los resultados históricos siguen siendo del modelo OHLC. La revisión visual del navegador no se realizó; la revisión automática había bloqueado su acceso por límite de uso. Se verificaron código, renderizador local y API. Las pruebas no guardaron estrategias en la biblioteca ni cambiaron asignaciones de trading.
'''
(root/'README.md').write_text(text,encoding='utf-8')
print(json.dumps({k:v for k,v in summary.items() if k!='runs'}))
