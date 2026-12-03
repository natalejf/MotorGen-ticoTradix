# Validación de gestión de cuentas

## Asignación y eliminación

Se probaron los controles con cuentas y brokers ficticios. No se iniciaron algoritmos ni se enviaron órdenes a las cuentas del usuario.

- 113 pruebas Python aprobadas: conexiones, eliminación, ejecución MT5/NT8, copia cruzada, diagnóstico EA y módulo Perps.
- 21 pruebas aprobadas en el grupo de conexiones, eliminación Perps y algoritmos MFP/RocketPass MFP; este grupo incluye pruebas ya presentes en el anterior.
- Después de separar las verificaciones puntuales de los snapshots del ejecutor, 38 pruebas relevantes volvieron a pasar.
- 8 pruebas Node aprobadas: cuenta fija, confirmación de desvinculación, ocupación durante CLOSING, alias de cuentas NinjaTrader, selector general, vinculación MFP y renderizado/filtros de las tres plataformas.
- Sintaxis comprobada de los archivos JavaScript modificados.

## Revisión en navegador

Vista aislada con datos ficticios: tarjetas MT5/NT8/MFP, selector general de plataformas, formulario MT5, selección de portafolio, cuenta fija y gestión de tamaño, cancelación del diálogo de eliminación y filtro de actividad. Se corrigió un estilo que hacía visible un botón marcado como hidden.

La revisión no acredita conexión real ni ejecución en brokers. El servidor real debe reiniciarse para cargar los endpoints nuevos y el navegador debe recargar los recursos.

## Pruebas antiguas de NinjaTrader

Dos pruebas de test_ninja_bridge.py fallan al esperar HTTP 200 para editar grupos reservados, mientras el servidor devuelve HTTP 409:

- test_groups_apply_ack_and_start_require_matching_group_and_sim_accounts
- test_second_five_accounts_and_emergency_use_applied_not_edited_scope

Se reprodujeron los mismos dos fallos en una copia aislada del commit base 1655dd7, sin los cambios de esta tarea. No se debilitó el bloqueo de los grupos para hacer pasar estas expectativas antiguas.


## Rediseño de tarjetas y recuperación MT5

- Referencia visual consultada: capturas públicas de TradingNote en /docs/cuentas/list.webp y /docs/cuentas/new-account-modal.webp. Se adaptó su estructura de tarjetas, menú de opciones y selector de plataformas a la identidad de Stratix.
- Cuadrícula única con una acción visible por cuenta. Los estados CLOSING anteriores también desaparecen de las asignaciones en tarjeta y conservan su seguimiento en Cierres pendientes.
- 85 pruebas Python aprobadas: recuperación EA, cambio EA/Python con CLOSING, identidad y magic preservados, validación de terminales, URL real de vinculación y controles del ejecutor.
- 11 pruebas Node aprobadas, incluidas cancelación del asistente y desvinculación visible separada del cierre.
- Revisión visual en navegador con datos ficticios: tarjeta compacta, menú, AccountID y datos persistentes, cambio visual a Python y selector de plataformas mediante tarjetas. No se enviaron órdenes ni se cambiaron las cuentas del usuario.


## Eliminación inmediata, métricas y bloqueo de portafolios

- La eliminación/desvinculación retira el vínculo de la interfaz inmediatamente y archiva las referencias pendientes. Pruebas actualizadas para MT5/NT8/MFP; no se ejecutaron eliminaciones sobre las cuentas del usuario.
- Se comprobaron PnL neto de ejecuciones, exclusión de depósitos, fees y posiciones parciales; el selector conserva carpetas y busca sin depender de acentos.
- 100 pruebas Python de cuentas, métricas, ejecución y puentes aprobadas; después de corregir el motor, 29 pruebas relevantes adicionales también pasaron (hay solapamiento entre grupos). 14 pruebas Node aprobadas.
- El ranking de portafolios contenía los trades completos de sus algoritmos. Las respuestas periódicas son ahora resúmenes y el detalle se solicita aparte. Una prueba con 20.000 trades por algoritmo comprueba que no se serialicen en el ranking; la detención del API no espera al join del worker.
- El EA reinicia el error antes de WebRequest, captura su resultado antes de convertir buffers y evita convertir arrays de respuesta vacíos. Error 4006 significa array inválido según la documentación MQL5; no acredita por sí mismo un problema de clave.
- EA v1.04 compilado con MetaEditor: 0 errores, 0 advertencias. No se instaló ni ejecutó en el terminal del usuario.
- Revisión de navegador aislada: buscador, carpeta Forex, estado sin resultados, selección explícita y PnL positivo/negativo con cuentas ficticias.

- Se separó /api/perps/algorithms/status del catálogo completo para que Cuentas no vuelva a leer los historiales de la biblioteca cada tres segundos. La carga del catálogo completo se traslada fuera del event loop; hay una prueba específica que lo verifica.


## Señal institucional bloqueada por incompatibilidad EA

Se identificó una instalación anterior del EA sin daily_pnl frente a una asignación con presupuesto institucional. La lectura del registro distinguió la aparición de una señal de la ausencia de un envío de orden. La revisión fue de solo lectura: no se reenvió la señal ni se actualizó el EA que estaba ejecutándose en el terminal.

Se añadió una excepción específica con el nombre del método faltante, pausa de entradas por incompatibilidad, estado ENTRY_BLOCKED y distinción ORDER_PENDING/EXECUTED/ORDER_UNCERTAIN. El ID y el tipo de entrada se incluyen en la telemetría para diferenciar algoritmos con nombres iguales. Pasaron 91 pruebas de semántica MT5, transporte EA, sesiones y copia; la prueba de un EA antiguo comprueba que no se genere ningún envío ni registro de acción de broker.


## Relanzamientos periódicos del conector

Se detectó que la exclusividad de treinta segundos se renovaba en el hilo que evaluaba el portafolio. Un ciclo largo podía agotar ese plazo y hacer que el poll del EA lanzara otro proceso. Se implementó un heartbeat independiente y renovación restringida al propietario existente; la pérdida de propietario impide enviar nuevas órdenes desde el proceso anterior.

Pasaron 95 pruebas de exclusividad, semántica MT5, sesiones, transporte EA y copia. Las pruebas comprueban un ciclo más largo que el TTL inicial, la ausencia de nuevos lanzamientos durante ese ciclo y el bloqueo irreversible del propietario anterior tras perder la exclusividad. Se añadió telemetría autenticada del EA separada del snapshot para distinguir conexión de procesamiento.

La comprobación de la cuenta del usuario fue de lectura: identidad demo hedging, conexión al broker, permisos de trading, lectura daily_pnl y cotizaciones. No se abrieron operaciones ni se modificaron los límites de spread o riesgo.


## Retirada del filtro de spread solicitada por el usuario

Se eliminó la condición de spread máximo del ejecutor, el campo del formulario y su configuración en nuevas asignaciones. Los clientes antiguos pueden enviar el campo sin volver a habilitarlo. Una prueba de apertura simulada con 250 puntos de spread y un límite antiguo de 1 punto verifica que se utilice el ask real y se permita el envío.

En el primer grupo de comprobaciones pasaron 62 casos y falló un caso parametrizado SELL LIMIT sin envío; su repetición aislada pasó, al igual que la prueba nueva de spread. Se volvió a comprobar el módulo de semántica completo para verificar las entradas pendientes.
La repetición completa del módulo de semántica MT5 terminó con 25 pruebas aprobadas.
