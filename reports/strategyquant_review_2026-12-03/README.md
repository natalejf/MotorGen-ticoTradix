# Resultados aprobados y diagnóstico de filtros

Trabajo iniciado el 3 de diciembre y completado el 4 de diciembre de 2026, hora de Buenos Aires.

## Cambios aplicados

- Resultados consulta `/api/candidates`, que devuelve la lista aprobada. El renderizador también excluye resultados rechazados restaurados o recibidos por un cliente antiguo.
- Se eliminó el selector de descubrimientos/en estudio, el botón para mostrar rechazados y sus contadores en el encabezado de resultados. Los ejemplos retenidos quedan internos, con sus resúmenes exclusivamente en diagnóstico.
- Cada filtro muestra porcentaje, cantidad y denominador, con una barra visual. El denominador son evaluaciones clasificadas, incluidas reevaluaciones genéticas; no hipótesis independientes.
- Una estrategia puede fallar varios filtros. Sus porcentajes pueden sumar más de 100%. La tasa global aprobada/rechazada se calcula por decisiones, sin sumar rechazos solapados.
- La clasificación al evaluar se distingue de los aprobados retenidos: duplicación, cupo Top y posteriores reclasificaciones pueden reducir la lista. DSR cambia al crecer la búsqueda; una aprobación durante ella puede perderse al actualizar el presupuesto de pruebas.
- Los contadores se guardan al guardar una sesión y se limpian junto con los resultados. Los registros antiguos sólo conservan motivos disponibles: no se reconstruye ni inventa su tasa global de aprobación.
- Cero operaciones impide aprobar incluso con umbrales numéricos desactivados. Cuando una simulación de fondeo rechaza por pass rate configurado, ese motivo también se registra.

No se modificaron los umbrales predeterminados, las asignaciones a cuentas ni el modelo de ejecución de los algoritmos.

## Documentación de StrategyQuant revisada

| Fuente oficial | Hecho documentado | Implicación para Stratix |
|---|---|---|
| [Genetic Algorithm Options](https://strategyquant.com/doc-new/genetic-algorithm-options/) | Filtros iniciales mínimos, islas, migración, decimación, sangre nueva y reinicios por estancamiento | La población interna puede contener padres que aún no merecen guardarse como resultados. Las mejoras de búsqueda deben probarse, sin relajar automáticamente la admisión final. |
| [Ranking](https://strategyquant.com/doc-new/ranking/) | Fitness, límite de databank y condiciones configurables sobre IS, OOS y robustez son controles distintos | No existe en esta página un único paquete universal de umbrales ni una obligación universal DSR 0,50. |
| [Automatic dismissal rules](https://strategyquant.com/doc/strategyquant/understanding-automatic-dismissal-rules/) | Diagnósticos de descarte, ausencia de operaciones y controles sobre operaciones ambiguas, pendientes y otros problemas | La explicación del descarte forma parte del producto. El artículo es de 2019: sus cifras no se copiaron como supuestos valores actuales obligatorios. |
| [Data settings](https://strategyquant.com/doc-new/data-settings/) | Separa entrenamiento, validación y OOS; permite precisión de ticks para comprobación final | Dividir después un histórico ya utilizado para seleccionar reglas no convierte sus tramos en datos desconocidos. OHLC no certifica ejecución en broker. |
| [Cross-Checks](https://strategyquant.com/doc-new/cross-checks/) | Pruebas adicionales durante construcción o retest para perturbaciones de datos, parámetros y componentes | Un aprobado por clasificación no debe confundirse con robustez demostrada. |

La documentación pública no expone todo el código propietario. No se certifica equivalencia matemática con SQ ni se atribuye a sus filtros una garantía de rentabilidad futura.

## Pruebas controladas del motor

Se realizaron tres búsquedas locales, cada una con semilla 761, 35 generaciones de 48 individuos, XAUUSD H1/D1 y el período 2024-08-10 a 2026-08-11. Los filtros finales se mantuvieron: Sharpe 0,60, PF 1,20, mínimo 50 trades, win rate 35%, DD 20%, beneficio no negativo y DSR 0,50. Sin cuentas, órdenes ni guardado de estrategias en bibliotecas.

| Variante | Evaluaciones | Aprobaciones al evaluar | Aprobados retenidos al final |
|---|---:|---:|---:|
| Selección actual por distancia a clasificación + Pareto | 1680 | 7 | 0 |
| Selección experimental: sólo actividad antes de Pareto | 1680 | 9 | 0 |
| Selección experimental anterior + Calmar y salidas ATR | 1680 | 3 | 0 |

Total: **5040 evaluaciones**. Las dos variantes experimentales no se adoptaron en producción. El tercer caso cambia dos variables y no permite aislar un efecto causal de Calmar. Una única semilla tampoco permite concluir que un método sea universalmente superior.

En la selección actual, DSR falló en el 99,5% de las evaluaciones, Sharpe en el 43,6%, operaciones en el 33,5% y PF en el 34,5%. El mejor registro cercano a la clasificación llegó a Sharpe 2,29, con referente DSR aproximado de 2,75 y DSR 0,224. Buscar más no garantiza que aumente la lista: también cambia el ajuste por selección múltiple.

Los archivos `classification_parents.json`, `activity_parents.json`, `activity_calmar_atr.json` y `experiments_summary.json` contienen configuración y resultados. `reports/compare_sq_selection.py` reproduce las pruebas. Los recuentos de métricas distintas del análisis no sustituyen al denominador de evaluaciones de `classification_diagnostics`.

## Qué es DSR y qué se verificó en SQ

DSR ajusta la evaluación del Sharpe por selección múltiple y características de los retornos. No representa la probabilidad de ganar la siguiente operación. Fuente: [Bailey y López de Prado](https://davidhbailey.com/dhbpapers/deflated-sharpe.pdf).

No se confirmó que sea un requisito obligatorio estándar del Builder de SQ. Además de la documentación de Ranking, se revisó [este artículo de Ivan Hudec alojado en StrategyQuant](https://strategyquant.com/blog/how-to-build-strategyquant-blocks-groups-templates-with-ai/): describe DSR/PBO en una fábrica adicional en desarrollo; el autor aclara que esa parte no estaba publicada. No es prueba de que todo algoritmo generado por SQ deba superar DSR.

Por tanto, DSR 0,50 fue una elección de Stratix, no una obligación heredada de StrategyQuant. Su mínimo sigue siendo configurable. Desactivarlo como filtro no modifica los trades ni vuelve robustos los candidatos: cambia la admisión. Se mantiene el cálculo para análisis. En la comparación previa con TradingNote, el perfil observado sin DSR produjo 15 candidatos en 6000 evaluaciones; no eran aprobados por DSR 0,50. Véase `reports/tradingnote_comparison_2026-12-03/README.md` para el retest reservado de esos candidatos.

## Actualización local y comprobaciones

El usuario autorizó detener su búsqueda para aplicar los cambios conservando resultados. Se detuvo en **12321 evaluaciones**, con 30 ejemplos internos y cero aprobados. Se respaldaron y restauraron todos sus identificadores y recuentos disponibles, sin guardar algoritmos en bibliotecas ni tocar cuentas. El motor quedó detenido. La sesión técnica temporal se retiró después de verificar la restauración. Los respaldos completos permanecen sólo en archivos locales ignorados por Git; no se publican con este informe.

La lista aprobada de la API devuelve cero y la consulta interna conserva los 30 ejemplos. `live_update_verified.json` registra la comprobación. Para esa sesión anterior se muestran porcentajes por filtro sobre el total conocido, sin inventar la unión de rechazos que el código anterior no registraba.

**120 pruebas Python y 19 Node pasaron.** Se verificaron aislamiento de diagnósticos, porcentajes solapados, restauración, limpieza, filtro estricto de tarjetas, petición de aprobados y conservación de filtros WF/MV del usuario. `render_verified.json` confirma que tres registros históricos rechazados ya no producen tarjetas.

Se comprobó en el navegador la lista vacía de aprobados con la versión nueva. La comprobación visual adicional de las barras quedó limitada por demoras del navegador; sus porcentajes y estructura se comprobaron con el renderizador y la API. Estos controles no certifican resultados futuros ni ejecución real en MT5/Ninja.
