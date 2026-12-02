# Creador y robustez

## Dimensionamiento por destino

La configuración por cuenta se amplió después de esta revisión: ver
[Tamaños por cuenta](TAMANOS_POR_CUENTA.md) para el selector actual y el modo
institucional de algoritmos y portafolios.

La regla común es presupuesto monetario de riesgo dividido por pérdida por unidad
hasta el stop. Las unidades dependen del destino:

- MT5 usa `order_calc_profit` para calcular la pérdida de un lote en la moneda
  de la cuenta, ajusta al paso/mínimo/máximo del broker y comprueba el riesgo.
- NinjaTrader usa contratos enteros y el valor por punto del instrumento enviado
  por el puente. El número de contratos configurado es un límite de la asignación;
  no equivale a los lotes del backtest. Si excede el riesgo permitido, no abre.
  Las ponderaciones de un portafolio distribuyen riesgo, no fracciones de contrato.
- MFP calcula notional desde riesgo USD y distancia al stop, aplica el límite
  notional de la asignación y convierte a cantidad según precio/contract_size.
  Redondea hacia abajo al size_step; un tamaño inferior al mínimo se rechaza.
  El apalancamiento enviado queda limitado por el máximo oficial del mercado.
  La validación final de colateral y exposición corresponde al servidor MFP.

Ejemplo teórico sin costes: riesgo $10 y stop del 0,5% implican $2.000 de notional.
Con 2x requiere aproximadamente $1.000 de margen; con 10x, $200. El riesgo de
precio hasta el stop sigue siendo $10. Si la asignación limita el notional a
$1.000, se reduce el tamaño y ese riesgo teórico a $5. Comisiones, funding,
slippage y liquidación requieren consideración adicional: el SL no garantiza
una pérdida monetaria exacta. No se utiliza apalancamiento para multiplicar
automáticamente el riesgo ni se convierte 1 lote en 1 contrato.

Referencias:

- [MQL5: OrderCalcProfit](https://www.mql5.com/en/book/automation/experts/experts_ordercalcprofit)
- [CME: tamaño de posición](https://www.cmegroup.com/education/courses/trade-and-risk-management/proper-position-size)
- [MFP: ejecución, margen y apalancamiento](https://docs.myfundedperpetuals.com/guides/trading-guide)

## Generación y clasificación

La mezcla elige entre 2 y 5 indicadores compatibles. El rango de reglas por lado
es configurable entre 2 y 5, limitado por los indicadores disponibles. Cruce y
mutación conservan los límites de condiciones. Mercado permanece disponible;
Límite y Stop varían. ATR clásico y Estructura permanecen disponibles; las demás
salidas varían. Estos son modos alternativos: no se fuerzan simultáneamente en
una misma estrategia. Seleccionar una salida no implica compatibilidad live
en todos los destinos; MFP mantiene su comprobación estricta de capacidades.

Perfil equilibrado de exploración, editable y restaurable desde la interfaz:

| Criterio | Umbral |
|---|---:|
| Win rate | 35% |
| Operaciones | 50 |
| Drawdown | máximo 20% |
| Beneficio neto | mínimo $0 |
| Sharpe | 0,6 |
| Profit factor | 1,2 |
| DSR | 0,50 |

Es un punto de partida de investigación, no un estándar universal ni aprobación
para operar. Se evita imponer un win rate alto que elimine estrategias con mayor
recompensa/riesgo, se aumenta la muestra mínima respecto a 30 operaciones y el
DSR respecto a 0,30, y se reserva la exigencia de robustez para la etapa posterior.
En D1 estos mínimos pueden descartar estrategias poco frecuentes; deben revisarse
según muestra y horizonte. DSR 0,50 no equivale a confianza estadística del 95%.

## Validadores y retest

Los filtros de resultados existentes son **Walk Forward** y **Multiverso**.
Se comprobó que excluyen fallidos, pendientes y no evaluados y que, juntos,
exigen ambos aprobados. La exploración solo aplica estos validadores a los
Top N configurados al aceptar un candidato. No valida automáticamente todo el
catálogo, ni ofrece un filtro Monte Carlo en esa lista.

El retest vuelve a calcular las estrategias guardadas y añade capas:

1. Walk Forward: ventanas fuera de muestra; devuelve eficiencia, Sharpe y tasa
   de ventanas aprobadas. Se eliminó la aprobación alternativa con umbrales
   inferiores a los configurados. Retornos IS/OOS se comparan por barra para
   compensar la distinta duración de ambos tramos.
2. Monte Carlo: 1.000 muestras bootstrap de P&L con omisión de operaciones;
   percentil 95 de drawdown, probabilidad de ruina y rentabilidad. Añade un
   backtest con estrés de costes ×1,5 sobre los supuestos estándar del retest.
   No modela por sí solo el margen de Perps ni las condiciones reales del broker.
3. Multiverso: 60 mercados sintéticos por defecto (25 en exploración),
   generados mediante bloques de retornos y clasificados por régimen.
4. Meseta: sensibilidad de la estrategia a parámetros vecinos.

Antes el score podía compensar una capa fallida. Ahora la aprobación exige
las cuatro capas, estrés de costes aprobado, al menos 30 operaciones, score ≥65,
WFE ≥0,50, tasa de ventanas ≥60% y drawdown Monte Carlo P95 ≤15%.
Un score alto por sí solo puede quedar MODERADO y sin aprobación.
La confirmación MTF se reconstruye causalmente cuando el retest no recibe
explícitamente la serie superior; ya no se omite silenciosamente.

Se recalculan los trades en vez de reutilizar muestras antiguas. Los errores
de evaluación aparecen en la respuesta y en pantalla; los resultados anteriores
a esta revisión requieren nuevo retest y no se envían como aprobados a portafolios.
El retest reutiliza datos históricos: no es una prueba prospectiva independiente
ni elimina el sesgo de selección si se vuelve a optimizar mirando sus resultados.
