# Comparación DSR — 4 de diciembre de 2026

## Prueba real en TradingNote

Se creó mediante su interfaz una sesión nueva autorizada por el usuario, sin modificar sesiones anteriores ni vincular estrategias a cuentas.

- Sesión: `Comparación DSR Stratix`, https://app.tradingnote.co/algo-creator/45978
- Exploración: `57288`, aleatoria, finalizada normalmente.
- XAUUSD, H1 y D1; 3.000 combinaciones por temporalidad, 6.000 evaluadas.
- Período solicitado y mostrado: 2024-08-10 a 2026-08-11; depósito inicial 10.000 USD.
- Modelado OHLC, Long + Short, sizing compuesto, temporalidades individuales.
- Indicadores habilitados: RSI, MA cruce, Bollinger y EMA 200. La interfaz dice que cada candidato usa 1–3 indicadores.
- Filtros: Sharpe mínimo 1,2; drawdown máximo 15%; win rate mínimo 50%; **DSR mínimo 0,50**. Se verificó nuevamente ese valor después de finalizar.
- Frecuencia mínima/máxima en automático; Walk-Forward y Multiverso no se aplicaron (requieren otro plan).

Resultado observado: encabezado **24 pasan filtros / 24 candidatas**, con **24 tarjetas visibles, todas D1**. DSR mostrados, en orden de las tarjetas:

`0.11, 0.08, 0.09, 0.08, 0.06, 0.08, 0.03, 0.02, 0.03, 0.04, 0.04, 0.03, 0.01, 0.02, 0.02, 0.01, 0.02, 0.02, 0.02, 0.02, 0.01, 0.01, 0.01, 0.02`.

Ninguno alcanza 0,50, ni siquiera 0,30. El primero, `EMA(5) + SMA(165) SL:1.4 TP:3.4 [trail:0.8atr] [L+S]`, muestra Sharpe 2,02, DD 4,26%, WR 51,32%, PF 2,41, 76 operaciones y DSR 0,11.

El texto de ayuda de DSR en la propia aplicación explica que, cuando ese filtro deja cero candidatos, conserva los candidatos y emite un aviso. La ejecución observada es compatible con esa excepción: devuelve resultados inferiores al umbral configurado. **No se observó un aviso separado al finalizar**; no se afirma que se haya mostrado. El contador «pasan filtros» no demuestra aprobación de DSR. No se inspeccionó código privado ni APIs internas de TradingNote.

La sesión quedó abierta en sus resultados. Los candidatos no fueron guardados en Mis Algoritmos ni enviados a ejecución. La plataforma indica limpieza automática de candidatos sin guardar a los siete días.

## Comparación con Stratix

La prueba anterior reproducible de Stratix está en `../tradingnote_comparison_2026-12-03/observed_filters_experiment.json`: 6.000 combinaciones, mismo símbolo, temporalidades y período, con DSR desactivado. Conservó 15 candidatos que superaron los filtros básicos. Al calcular DSR final sobre esos mismos candidatos, ninguno alcanza 0,30 o 0,50.

Por tanto, ambas pruebas encuentran candidatos con métricas básicas aceptables pero DSR insuficiente. La diferencia comprobada está en la admisión: **Stratix exige el umbral; TradingNote devolvió candidatos que no lo alcanzaron**. Esto resuelve la aparente contradicción de esta prueba, no demuestra que TradingNote nunca encuentre candidatos con DSR alto.

Las búsquedas no son equivalentes bit a bit: no comparten semilla, reglas internas ni necesariamente históricos y costos idénticos. TradingNote genera 1–3 indicadores por candidato; Stratix estaba configurado para 2–5 condiciones. No se puede atribuir la diferencia de 24 frente a 15 exclusivamente al motor ni concluir superioridad estadística a partir de esos conteos.

## Auditoría independiente de la fórmula

Ejecutar desde la raíz: `python reports/audit_dsr_reference.py`.

El script usa una implementación separada con `statistics.NormalDist`, reproduce tres ejemplos del trabajo original de Bailey y López de Prado y vuelve a backtestear los 15 candidatos reales para reconstruir sus retornos diarios. Compara resultados, número de operaciones, beneficios y DSR sin cambiar los filtros del programa.

- Ejemplos publicados: 0,9004; 0,9505; 0,9505. Coinciden con el cálculo independiente; producción coincide dentro de su redondeo a tres decimales.
- Los 15 candidatos coinciden con el cálculo independiente; error máximo por redondeo: 0,0004182.
- Ninguno de esos 15 alcanza DSR 0,50.
- Detalle numérico: `formula_audit.json`.

Fuente primaria: https://davidhbailey.com/dhbpapers/deflated-sharpe.pdf, páginas impresas 8–9 (páginas PDF 9–10). Los momentos publicados se fijan explícitamente en la prueba de fórmula; no son datos de mercado inventados.

Esta comprobación valida la fórmula con los parámetros suministrados. **No valida la independencia de todas las hipótesis, un número efectivo de pruebas correlacionadas ni equivalencia con la implementación interna de TradingNote.** Stratix cuenta hipótesis únicas por símbolo y temporalidad; queda pendiente evaluar de forma separada si conviene estimar pruebas efectivamente independientes. No corresponde reducir arbitrariamente ese número para forzar aprobaciones.

## Decisión

No se modificaron umbrales, código de producción ni cuentas de trading. No se incorporó la excepción de TradingNote que admite candidatos inferiores al DSR pedido. La eficiencia de la búsqueda y la validación fuera de muestra siguen siendo asuntos distintos: quitar DSR permite ver más candidatos, pero no convierte por sí solo sus resultados históricos en evidencia de rendimiento futuro.
