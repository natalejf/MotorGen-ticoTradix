# Diagnóstico de generación · 3 de diciembre de 2026

## Qué se comprobó

Se reprodujo la falta de resultados: la última ejecución del usuario había evaluado 511 estrategias NASDAQ H4 y rechazado todas, incluyendo Sharpe y DSR en los 511 casos. No era un problema de renderizado: `/api/candidates` devolvía cero candidatos.

Se recorrieron los **34 activos y las cinco temporalidades disponibles, M15/M30/H1/H4/D1**. Cada una de las 170 celdas probó dos estrategias de control y doce combinaciones del generador sobre todo el histórico disponible dentro de 2016-12-03 a 2026-12-02. La cobertura intradía depende de la fuente disponible; no se inventan velas para completar diez años. En total fueron **4.760 evaluaciones** entre el barrido anterior y el corregido. Se usaron datos locales, sin descargas de sustitución ni conexiones a cuentas.

Los filtros de ambos barridos fueron idénticos: al menos 50 operaciones, Sharpe 0,6, PF 1,2, win rate 35 %, beneficio no negativo, DD máximo 20 % y DSR 0,5. Capital USD 10.000, riesgo simulado 0,5 % por operación, spread del instrumento, slippage de 0,5 pips, comisión USD 5/lote y swap cero. El riesgo de este experimento no cambia los tamaños guardados del usuario.

## Errores corregidos

- **Frecuencias incompatibles en DSR:** el Sharpe ya estaba anualizado a partir de retornos diarios, pero DSR tomaba PnL monetario por operación para los momentos y el número de observaciones. Ahora usa los retornos diarios completos de equity y convierte coherentemente Sharpe, varianza y benchmark a la misma frecuencia. Los retornos se conservan también en la evaluación por procesos. Se reemplazó la aproximación del máximo esperado por la fórmula de cuantiles de [Bailey y López de Prado](https://davidhbailey.com/dhbpapers/deflated-sharpe.pdf). Esto conserva la penalización por múltiples ensayos; no elimina el filtro.
- **Combinaciones inertes:** podían exigirse varios cruces independientes exactamente en la misma vela. Con los operadores habituales, se conserva un evento y los demás indicadores actúan como estados. No se cambia ningún algoritmo ya guardado. Si el usuario permite exclusivamente operadores de cruce, se respetan esos operadores: no se habilitan comparaciones que haya desmarcado.
- **Medias repetidas contradictorias:** se normaliza la orientación rápido/lento para no exigir simultáneamente A>B y B>A al generar combinaciones de medias. Se respetan los periodos y operadores seleccionados.
- **Diagnóstico insuficiente:** el servidor y la web muestran el mejor ensayo cercano a los filtros, sus valores y todos los motivos de rechazo. Está separado de los aprobados y no permite confundir un rechazado con una estrategia validada.
- **Valores predeterminados inconsistentes:** `/api/config-defaults` publicaba valores distintos de los que realmente usa el modelo de exploración. Ahora se derivan del mismo modelo. No se bajaron los umbrales reales de admisión.

## Resultado del barrido

| Comprobación | Antes | Corregido |
| --- | ---: | ---: |
| Celdas par/temporalidad | 170 | 170 |
| Evaluaciones | 2.380 | 2.380 |
| Estrategias con operaciones | 1.733 | 2.023 |
| Estrategias con beneficio positivo | 325 | 315 |
| Superan todos los filtros de clasificación | 0 | 2 |
| Excepciones de datos o cálculo | 0 | 0 |

Los dos aprobados incluyen un control USDCAD H4 y un algoritmo generado XAGUSD H4. El generado tiene 116 operaciones, Sharpe 0,72, PF 1,82 y DSR 0,700 en este barrido. No se atribuye a ninguno una validación de robustez ni una verificación en bróker.

[Tabla completa por activo y temporalidad](coverage.md) · [Cobertura con fechas y fuente](coverage.csv) · [Resumen numérico](summary.json). Los JSON `before.json` y `after_complete.json` conservan los resultados y el mejor ensayo de cada celda; permiten revisar que una estrategia opere aunque no supere los filtros.

## Prueba del motor completo

Además se ejecutó `GeneticEngine.start_exploration` de forma aislada: ocho generaciones de 48 individuos sobre NASDAQ/XAGUSD/USDCAD H4, nueve indicadores, combinaciones de dos a cinco, criterios estándar y validadores adicionales desactivados para aislar la admisión. Las 384 evaluaciones finalizaron sin excepción y no aceptaron candidatos. El ensayo más cercano tenía beneficio positivo, 160 operaciones, Sharpe 0,70 y PF 1,79, pero DSR 0,022: se rechazó correctamente y no se forzó su aprobación. Detalles en `engine_probe.json`.

La corrección elimina errores de búsqueda y estadística; **no garantiza estrategias aprobadas en cada activo o en cada tanda corta**. Los 476 ensayos por temporalidad de cada barrido tampoco son una exploración exhaustiva del espacio de parámetros. Los casos sin aprobados por PF, Sharpe o robustez no deben llenarse artificialmente con resultados que no cumplen.

## Validación y puesta en marcha

Pasaron 93 pruebas Python de estadística, transporte de retornos, creación, robustez, instancias y simulación; una prueba JavaScript verifica el diagnóstico, su reinicio y que los rechazados no figuren como aprobados. Se comprobaron sintaxis y diff.

Se recargó el servidor local únicamente después de verificar que ambos motores estaban detenidos y que no había candidatos o portafolios sin guardar. Las cuentas y las asignaciones persistentes no se borraron ni se cambiaron. No se enviaron órdenes. El navegador necesita recargar la página para recibir la nueva sección de diagnóstico.

Esta es una prueba de funcionamiento y clasificación sobre históricos, no una prueba del Strategy Tester de MT5 ni una certificación de rentabilidad futura. No se reintrodujeron las hipótesis optimistas del simulador anterior y no se rebajaron los filtros para conseguir aprobados.
