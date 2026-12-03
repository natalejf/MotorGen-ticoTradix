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
