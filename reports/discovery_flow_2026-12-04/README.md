# Descubrimiento y validación independientes

Implementado el 4 de diciembre de 2026.

## Uso

1. En Motor Genético → Filtros, elegir DSR: excepción si no hay aprobadas (predeterminado), estricto o desactivado. Los demás filtros siguen siendo obligatorios.
2. La excepción conserva candidatos que solo incumplen DSR y lo indica en tarjetas, detalle y contadores. No altera el valor DSR ni sus motivos de rechazo. El límite de resultados configurado también se aplica a ese conjunto.
3. Walk-Forward y Multiverso durante la generación están desactivados por defecto, en la pestaña Validación. Los filtros de visualización «solo aprobadas WF/MV» siguen disponibles y requieren resultados reales de esas pruebas.
4. Guardar candidatos en una carpeta. En Mis Algoritmos, dentro de la carpeta o en la vista de estrategias, usar «Validar esta carpeta».
5. Elegir Monte Carlo, Walk-Forward, Multiverso o suite completa. La biblioteca permite filtrar por cada prueba aprobada o por aprobación de toda la suite.
6. «Apartar las que no aprobaron» mueve los fallidos de esa carpeta a «Revisar - …». No borra registros ni mueve errores de evaluación o algoritmos cuyo contenido cambió después de evaluarlos. No se ejecuta automáticamente.

El antiguo Retest contenía cuatro capas; **no era solamente Monte Carlo**. Ahora la navegación dice «Monte Carlo y validación» y permite elegir. Monte Carlo ya implementaba simulaciones de secuencias de trades, omisiones y estrés de costos. Aprobar una prueba aislada nunca concede aprobación de la suite completa para portafolios.

## Motor y presentación

- Caché acotada a 16 backtests, exclusivamente dentro de una ejecución con sus mismos históricos y ajustes. Se reutilizan cromosomas idénticos, incluidos duplicados de un lote paralelo; se copian los resultados y se recalcula su clasificación con el presupuesto DSR actual.
- La deduplicación estadística por hipótesis única se conserva. Una prueba comprueba que seis cromosomas idénticos requieren un solo backtest tanto en modo serial como en lote paralelo, sin inflar el número de hipótesis.
- Se mantienen islas, migración, Pareto, inmigrantes ante estancamiento y mutación adaptativa existentes. No se cambió la fórmula DSR para forzar aprobaciones.
- Herramientas secundarias agrupadas; modelado/costos y evolución avanzada plegables; validación separada de búsqueda. Se conserva la estética de Stratix.
- Las sesiones antiguas conservan su política estricta original. Las nuevas guardan la política elegida.

## Verificación

- Búsqueda aislada reproducible: `python reports/verify_dsr_discovery_flow.py`.
- XAUUSD H1/D1, 2024-08-10 a 2026-08-11, semilla 751, 6.000 combinaciones, DSR 0,50 con excepción: **15 conservadas, cero aprobaciones estrictas**, todas con operaciones completas. Tiempo observado 147,67 segundos; no es un benchmark comparativo de aceleración.
- `historical_search.json`: configuración, conteos y métricas de esa búsqueda.
- `independent_validations.json`: tres pruebas sobre un candidato histórico. Aprobó Monte Carlo, no Walk-Forward ni Multiverso. Ningún resultado aislado obtuvo aprobación de suite.
- Regresiones del motor, sesiones, validación y workers: 75 pruebas Python; 24 pruebas Node de interfaz/guardado/filtros. Se comprobaron visualmente selector DSR, desactivación de umbral y navegación de validación en Chrome.
- No se modificaron asignaciones a cuentas ni se ejecutaron órdenes de trading.

## Fuentes consultadas

- Documentación de validación de TradingNote: https://tradingnote.co/es/docs/explorar-validacion y https://tradingnote.co/es/docs/monte-carlo . Se adopta la separación entre búsqueda, ventanas temporales, mercados sintéticos y secuencias de trades; no se afirma identidad de implementaciones privadas.
- Prueba observada del comportamiento DSR de TradingNote: `../dsr_comparison_2026-12-04/README.md`.
- Repositorio público DEAP: https://github.com/DEAP/deap . Se revisaron sus capacidades evolutivas y de evaluación paralela. No se copió código ni se añadió una dependencia: los mecanismos evolutivos principales ya existían y la mejora concreta aplicada fue evitar evaluaciones repetidas.

Conservar un candidato por excepción DSR amplía el conjunto disponible para investigar; no demuestra que tenga ventaja fuera de muestra ni sustituye los validadores posteriores.
