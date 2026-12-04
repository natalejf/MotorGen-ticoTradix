# Comparación directa con TradingNote

Revisión del 3 de diciembre de 2026 (hora de Buenos Aires). Se accedió a la cuenta ya abierta del usuario mediante su navegador. Sólo se consultaron sesiones, pestañas e historial; no se lanzaron exploraciones en TradingNote, no se consumieron cupos de generación ni se modificaron parámetros, cuentas o asignaciones. «Trello» fue aclarado por el usuario como «TradingNote».

## Filtros: valores observados, recomendaciones y nuestros valores

| Criterio | Sesión observada de TradingNote | Referencia pública de TradingNote | Stratix antes de esta revisión |
|---|---|---|---|
| Sharpe mínimo | 1,20 | Típico: 1,20 | 0,60 |
| Drawdown máximo | 15% | Típico: 15% | 20% |
| Win rate mínimo | 50% | Típico: 50% | 35% |
| DSR mínimo | Desactivado | 0,30 inicial; objetivo mayor que 0,50 | 0,50 obligatorio según configuración predeterminada |
| Universo de pruebas DSR | La ayuda indica activo × temporalidad | No detalla este ámbito en la tabla pública | Pool global de mercados mezclados |
| Frecuencia mínima | Ayuda: mínimo automático proporcional al período; campos sin cifra explícita | Sin umbral fijo de trades en esa tabla | 50 operaciones |
| Profit factor mínimo | Sin campo independiente visible en esa pestaña | No figura en esa tabla de filtros | 1,20 |

Fuente pública: [Optimización, fondeo y costos](https://tradingnote.co/es/docs/explorar-optimizacion). Son recomendaciones orientativas, no prueba de valores predeterminados de todas las cuentas ni garantía de resultados. La sesión consultada tenía DSR desactivado: **no era equivalente a nuestras búsquedas anteriores con DSR 0,50**. En los otros tres umbrales, la sesión observada era más exigente que Stratix.

La interfaz también indica que conserva los candidatos con aviso si DSR deja cero. En Stratix se mantienen estados de clasificación explícitos: fallar DSR no debe convertirse silenciosamente en aprobación. Una clasificación básica tampoco equivale a robustez validada.

## Diferencia de procedimiento

La guía oficial [Fábrica de algoritmos](https://tradingnote.co/es/docs/fabrica-de-algoritmos) propone empezar con índices u oro, generar sobre un período breve usando salidas ATR y ordenar por Calmar; después profundizar el análisis sobre finalistas y mantener datos reservados. Nuestra investigación anterior exploraba diez años completos, con score compuesto y múltiples salidas. Son problemas de búsqueda distintos; no cabe atribuir la diferencia únicamente a errores del generador.

La guía de [validación](https://tradingnote.co/es/docs/explorar-validacion) documenta WF opcional, test de un cuarto, modo validación, top 20, WFE ≥ 0,50, ventanas aprobadas ≥ 60% y Sharpe OOS ≥ 0,50. Multiverso también es opcional: 100 universos, equilibrado, top 3; considera sólido un score ≥ 75. Estos controles se reservan para finalistas y no son equivalentes al filtrado de resultados por métricas.

El código de Stratix ya dispone de varias de estas herramientas. La corrección pendiente de procedimiento es importante: parámetros elegidos usando todo el histórico no se vuelven «nunca vistos» por dividir después ese mismo histórico en ventanas. El modo de validación con parámetros fijos requiere identificar qué fechas estuvieron disponibles durante la selección. Debe conservarse un tramo reservado y registrarse por separado el resultado de cada etapa.

Las fuentes públicas no son completamente uniformes: una página presenta el score balanceado como inicio general, mientras la guía de fábrica recomienda Calmar. El material debe interpretarse como perfiles de trabajo y no como una única fórmula interna publicada. No se accedió al código propietario ni se puede afirmar equivalencia numérica de motores.

## Tutoriales de YouTube analizados

Se leyeron las transcripciones automáticas completas obtenidas por el navegador; no se conservan copias completas en el repositorio. Pueden contener errores de reconocimiento.

- [Creador de algoritmos](https://www.youtube.com/watch?v=WSBTTDn7gkE): 00:35–03:46 configura período reciente, dirección y universo reducido; 05:41–06:14 simplifica salidas a ATR y horarios; 13:16–15:56 explica filtros y validadores; 16:09–16:38 presenta resultados. El ejemplo utiliza Bitcoin en largos, RSI/EMA y un componente macro. No es una prueba equivalente a nuestros barridos multiactivo de diez años.
- [Backtesting](https://www.youtube.com/watch?v=VXxw0pH8n8A): 03:40–04:33 revisa operaciones visualmente; 06:01–12:16 acota rangos de parámetros; 13:38–14:51 muestra candidatos que fallan WF y Multiverso y decide descartarlos. El propio tutorial distingue resultados atractivos y validación apta para considerar capital real.

## Hallazgo en la cuenta

Una exploración histórica de XAUUSD H1/D1, de agosto de 2024 a agosto de 2026, muestra 6000 evaluaciones y 28 candidatos en contadores; el ranking visible simultáneamente muestra cero y un mensaje de que no superan los filtros. Se comprobó visualmente. No se pudo determinar si se debe a filtrado posterior, recuperación de datos o desajuste de interfaz: **no se interpretan esos 28 como estrategias robustas verificadas**. No se modificó esa exploración para forzar resultados.

## Corrección aplicada a Stratix

El conteo de hipótesis únicas y la distribución de Sharpe para DSR ahora se separan por activo y temporalidad. Se aplica tanto al admitir resultados como al reclasificarlos al avanzar la búsqueda. Las métricas registran `dsr_scope`, `dsr_market`, `dsr_trials` y el referente Sharpe; el estado expone los tamaños de cada pool. Se mantienen deduplicación y umbrales configurados.

Esto reproduce el ámbito indicado por la interfaz observada, no una certificación del código propietario. Un DSR por familia no debe presentarse como control global de todos los mercados elegidos posteriormente. Tampoco estima completamente la dependencia estadística entre variantes correlacionadas.

## Experimento controlado local

Archivo: `observed_filters_experiment.json`. Semilla 751, XAUUSD H1/D1, 2024-08-10 a 2026-08-11, 6000 combinaciones, capital 10.000, costes normales, entradas de mercado y EMA/SMA/RSI/Bollinger. Se mantuvieron los cuatro filtros principales observados: Sharpe 1,20, DD 15%, win rate 50%, DSR desactivado. Conservamos además nuestros requisitos de PF 1,20 y 50 operaciones. Los rangos, reglas internas, 2–5 indicadores, costes y sizing no son una réplica exacta de TradingNote.

**Resultado: 15 candidatos admitidos con ese perfil. Ninguno alcanza DSR 0,30 ni 0,50.** La distribución fue de 3036 hipótesis H1 y 2964 D1, sin mezclarlas. No se cambiaron los valores predeterminados de producción, ni se guardaron o ejecutaron estos candidatos en cuentas.

Se repitieron los backtests de los 15 candidatos congelados verificando coincidencia de métricas y registro completo. Después se probaron en 2026-08-12 a 2026-12-02 (tramo posterior excluido de esta selección): **6 de 15 fueron rentables y 9 no**. En el histórico extendido de 2016-08-10 a 2026-08-11, **10 de 15 fueron rentables**. Ser rentable no equivale a superar todos los filtros. El histórico extendido contiene el período de descubrimiento y no es OOS íntegro. El tramo reservado es corto y es un experimento histórico, no evidencia prospectiva en una cuenta. No se promovió ninguno para operar. Resultados en `replay_validation.json` y dos ejemplos con operaciones completas.

## Prioridades para un producto utilizable

1. Un embudo visible de descubierto → clasificación → validación estadística → reservado → paper; métricas de cada etapa y motivos de descarte, sin confundir etiquetas.
2. Perfiles de búsqueda documentados por activo/régimen, con presupuesto finito y períodos de generación y comprobación declarados antes de buscar. Conservar el archivo largo para contrastar estabilidad, sin exigir que cada candidato optimice simultáneamente todos sus años.
3. Separar familias de lógica, mantener diversidad y descartar duplicados; probar con rangos controlados y no juntar indicadores arbitrariamente sólo para llenar combinaciones.
4. Verificar ejecución y costes contra el broker destino; dimensionamiento, contrato/lote, símbolo, horarios y modelo de precios pueden cambiar el resultado. Una aprobación histórica no autoriza a asegurar rentabilidad futura.

Validación técnica: 117 pruebas Python y 18 Node. Los nuevos controles verifican aislamiento entre mercados y temporalidades, reclasificación, deduplicación y ausencia de cambios numéricos en una búsqueda de un solo mercado. La cuenta y los tutoriales sí pudieron revisarse mediante navegador en esta sesión.
