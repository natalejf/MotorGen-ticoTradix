# Evaluación de entradas y modelado histórico

## Referencia pública consultada el 3 de diciembre de 2026

Trading Note distingue dos comportamientos. Para algoritmos visuales, su guía [Del backtest al vivo](https://tradingnote.co/es/docs/del-backtest-al-vivo) describe entradas en vivo durante la vela y una opción de confirmación al cierre, desactivada inicialmente. También explica que el backtest decide al cierre: desactivar la confirmación puede cambiar las operaciones.

Su [IDE interno](https://tradingnote.co/es/docs/ide-interno) documenta una ejecución distinta: on_bar al cierre en vivo; on_tick solo en backtest. No debe extrapolarse esa limitación del IDE a todos sus algoritmos.

La [configuración de exploración](https://tradingnote.co/es/docs/explorar-configuracion) separa la precisión histórica (apertura, OHLC, refinamiento con M1, ticks) de la decisión de entrada en vivo.

## Comportamiento implementado en Stratix

Las nuevas asignaciones desde el formulario de ejecución MT5 muestran **Confirmar al cierre de vela**, inicialmente desmarcado:

- Marcado: señales sobre la última vela terminada; una entrada como máximo por vela.
- Desmarcado: señales sobre la vela en formación, recalculadas en cada consulta del ejecutor. Una señal falsa no consume la vela: una actualización posterior puede disparar la entrada. La reserva de entrada se persiste antes de enviar una orden. Oscilaciones de la condición y reinicios no habilitan otra entrada en la misma vela.
- El filtro superior MTF sigue usando únicamente velas superiores cerradas a la hora de decisión. Las salidas por número de velas cuentan velas terminadas.
- Las pendientes intravela expiran al terminar la vela actual. SL/TP y controles de riesgo conservan sus comprobaciones.
- Las asignaciones existentes sin el nuevo campo mantienen confirmación al cierre. Los clientes API también conservan ese valor por defecto; para optar por intravela envían `confirm_bar_close: false`.
- La modalidad elegida se guarda por asignación, aparece en el registro y en el panel de ejecución. Abrir una sesión existente no cambia su modalidad.

El conector actual consulta periódicamente. Esta implementación **no es un motor que reciba y procese cada tick**, y puede omitir movimientos ocurridos entre consultas, especialmente con portafolios grandes. El formulario lo indica expresamente.

El backtest conserva sus señales al cierre. La evaluación expone `signal_timing`, `backtest_timing` y `backtest_execution_match`: en modalidad intravela esta última es falsa. No se atribuyen las estadísticas históricas a una modalidad intravela equivalente. Los modos históricos sintéticos existentes tampoco se convierten en M1 o ticks reales.

Esta opción se implementa para MT5, tanto mediante EA como Python. NinjaTrader y Perps conservan su ejecución actual; el formulario no ofrece el control para NinjaTrader y la API MT5 rechaza aplicarlo a una cuenta NT8.

## Validación

Pruebas con bróker simulado: señal falsa seguida de verdadera dentro de la misma vela, deduplicación después de cerrar una posición y recuperar el estado persistido, confirmación al cierre, rechazo de vela obsoleta, pausa sin consumir la entrada y expiración de LIMIT/STOP. No se operan cuentas reales durante las pruebas.

Resultado de la verificación: 52 pruebas Python aprobadas entre ejecución intravela, semántica MT5 y copy trading; 12 comprobaciones JavaScript de gestión de cuentas aprobadas. Sintaxis Python/JavaScript y `git diff --check` verificados.

La instalación requiere cargar el servidor y el ejecutor actualizados. No se reiniciaron servicios ni se modificaron asignaciones activas como parte del desarrollo.
