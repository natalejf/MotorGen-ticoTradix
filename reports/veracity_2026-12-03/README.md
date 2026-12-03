# Auditoría del motor genético · 3 de diciembre de 2026

Se detectaron errores que alteraban materialmente los resultados. La curva anterior reproducía el cálculo del simulador, pero ese simulador no representaba correctamente varios eventos de ejecución. No deben usarse resultados antiguos sin retest.

## Ejecución real de investigación

El servidor local de la web estaba apagado. Se ejecutó la clase real `GeneticEngine` en un proceso separado, sin importar conectores ni operar cuentas. La exploración fue finita: EURUSD H1, ocho generaciones de 24 individuos, 192 evaluaciones. Se conservaron configuración, resultado original completo y su recalculación. No se guardaron algoritmos en la biblioteca del usuario.

Datos: 62.327 velas, desde el 4 de diciembre de 2016 a las 22:00 UTC hasta el 2 de diciembre de 2026 a las 23:00 UTC. Fuente `stratix_package`, revisión `a3257152127142c89d7b6881d10b0f1f`. El SHA-256 del parquet coincide con el manifiesto de la fuente. En el tramo usado hay cero timestamps duplicados, cero OHLC inválidos y cero precios NaN. Estas comprobaciones no certifican ausencia de huecos ni exactitud independiente del proveedor.

Costes: spread fijo de 1,5 pips, deslizamiento de 0,5 pips, comisión de USD 5 por lote y swap cero. Capital inicial USD 10.000, tamaño fijo de 0,1 lotes. Son hipótesis del experimento, no especificaciones verificadas de una cuenta Exness.

## Comparación del mismo algoritmo

Algoritmo `strat_69fad000`, denominado Algo D000 (EURUSD 1h), EMA200/ATR, sesión Londres y modificadores trailing/breakeven. Los parámetros y costes permanecen iguales entre ambos cálculos.

| Medida | Simulador anterior | Simulador corregido |
| --- | ---: | ---: |
| Balance final USD | 12.306,55 | 7.233,49 |
| Rentabilidad | +23,07 % | −27,67 % |
| Operaciones cerradas | 1.226 | 1.171 |
| Sharpe mostrado | 24,77 | −1,93 |
| Profit factor | 1,54 | 0,55 |
| Drawdown sobre equity a cierre | 1,30 % | 27,67 % |

El Sharpe de la curva **anterior**, recalculado con retornos diarios sin cambiar sus operaciones, es 1,3298. La caída adicional a −1,93 corresponde a las operaciones distintas del modelo corregido.

![Comparación de curvas](comparison.png)

## Verificación independiente

`reports/check_veracity.py` implementa por separado las condiciones EMA/ATR y el simulador necesario para este algoritmo, sin llamar al evaluador de condiciones, al motor de indicadores ni al kernel para construir el resultado de referencia. La comparación posterior sí consulta la salida de Stratix para contrastarla.

- Resultado anterior: 1.226 operaciones coincidentes; cero diferencias en entradas, salidas, dirección, motivos, PnL y balance. Cero diferencias en señales y puntos de equity/balance mostrados.
- Resultado corregido: 1.171 operaciones coincidentes; cero diferencias en los mismos campos. Error máximo de los puntos de equity y balance: USD 0,00. Sharpe y drawdown coinciden con la reconstrucción diaria/por vela independiente.
- Diferencias de uno a cuatro centavos entre la suma del PnL redondeado y el balance acumulado se deben al redondeo de cada operación; el acumulador interno conserva precisión adicional.

La referencia está limitada a las reglas utilizadas en este caso; no valida todas las familias de indicadores o estrategias.

## Errores corregidos

1. Sharpe calculado con una curva muestreada y una frecuencia de anualización diferente. Ahora se calcula con cierres diarios de equity completo y factor √252. Sortino también usa retornos diarios.
2. SL/TP no se comprobaban en la vela de entrada. Se detectaron 140 velas de entrada del modelo anterior que tocaron su SL inicial. Ahora la gestión incluye esa vela.
3. Tras cerrar dentro de una vela se podía abrir otra posición retrospectivamente al precio de apertura de esa misma vela. Se ordenaron los eventos para impedirlo.
4. Stops podían rellenarse a un precio no disponible cuando la apertura había superado el stop. Ahora se usa la apertura disponible con el deslizamiento previsto.
5. Trailing/breakeven OHLC usaban el máximo/mínimo final de una vela para modificar un stop y aplicarlo a otro extremo de esa misma vela sin conocer el orden. Ahora, en modo OHLC, los modificadores se actualizan en la apertura con información ya terminada. Esto define un modelo causal por vela; no reproduce un trailing por todos los ticks.
6. El gráfico usaba puntos periódicos que podían ocultar extremos y una línea suavizada. Ahora conserva extremos por tramo, sin suavizado; las métricas usan todas las observaciones. La interfaz explica el muestreo y marca cálculos de versiones anteriores como pendientes de retest.
7. La descripción textual no mostraba modificadores de salida ni el ajuste final del TP por R:R, y describía un tamaño fijo como porcentaje de riesgo. Se corrigió esa información.

La nueva ejecución del motor con todas las correcciones y los mismos filtros hizo 192 evaluaciones y aceptó **cero** candidatos. No se bajaron umbrales para obtener aprobados. Esto no demuestra que no existan estrategias válidas: solo describe esta exploración corta.

## Límites que permanecen

No se ejecutó el Strategy Tester de MT5. La exportación ejecutable de estrategias está deshabilitada en la API y no se usó un EA genérico como si fuera equivalente al algoritmo. No se modificaron ni enviaron órdenes a cuentas conectadas.

Esta auditoría prueba consistencia e identifica errores del modelo; no acredita fills de un bróker, rentabilidad futura ni igualdad entre una simulación OHLC y ejecución intravela. El OHLC no revela el recorrido real del precio. El DD medido es sobre equity a cierre de vela, no el máximo DD por tick. Los modos sintéticos no se consideran ticks reales. Quedan dos velas con SL y TP potencialmente alcanzables en el caso corregido; el modelo OHLC adopta prioridad de stop, sin inventar que ese fuera el recorrido real.

Los validadores adicionales Walk-Forward/Multiverso estuvieron desactivados para aislar esta auditoría de cálculo; no se atribuye a este algoritmo una validación de robustez. Las métricas y filtros estadísticos antiguos requieren recalcularse con el motor corregido.

Validación automatizada: 81 pruebas aprobadas de simulación, modos del motor, robustez del creador e instancias de indicadores. Se añadió cobertura específica para SL en la vela de entrada, gaps, reentradas retrospectivas, trailing sin precios futuros, Sharpe diario y curva completa.

Los CSV completos y el parquet congelado se conservan localmente en esta carpeta y se excluyen del repositorio para no duplicar el paquete histórico. Los JSON original/corregido e informes compactos acompañan al código. La generación final terminó; no se dejó un motor infinito ni se arrancó el servidor web o un conector.
