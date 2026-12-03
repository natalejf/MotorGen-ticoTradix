# Cuentas de Stratix

## Añadir y configurar

En **Cuentas → Añadir cuenta** se elige MetaTrader 5, NinjaTrader 8 o MyFundedPerps. Registrar una conexión no activa algoritmos.

- MT5: cuenta demo hedging, conectada mediante EA o puente Python. El EA utiliza un AccountID y una ConnectionKey por cuenta.
- NinjaTrader: AddOn Stratix, con cuentas Simulator/Playback autorizadas para ejecución. Si falta el AddOn, el selector abre su asistente de conexión.
- Perps: API oficial MFP. Guarda la conexión, verifica la API y selecciona la cuenta detectada desde **Configurar cuenta**. La clave se guarda protegida y no se devuelve al navegador.

El perfil presenta **Licencias y conexiones**, distinguiendo la clave del AddOn NinjaTrader de las conexiones MT5 y MFP. No se crea una licencia comercial MT5 adicional. El acceso Admin existente permanece ilimitado.

## Vincular y desvincular algoritmos o portafolios

Las tarjetas muestran una sola acción, **Ver cuenta**. El menú de tres puntos reúne la vinculación, la conexión y la eliminación. **Añadir cuenta** presenta las plataformas mediante tarjetas seleccionables. Desde el menú puedes seleccionar una fuente guardada y revisar sus símbolos y tamaño. La cuenta elegida queda fija durante esa revisión. En MT5/NT8, el botón final inicia la ejecución demo; en MFP, se conserva el flujo existente que guarda la asignación apagada y permite observación antes de activar live.

En MT5/NT8, **Desvincular** pide confirmar el cierre de las posiciones y la cancelación de órdenes de esa asignación. La estrategia desaparece inmediatamente de la tarjeta. Su seguimiento se conserva en **Cierres pendientes**, separado de las asignaciones visibles. Mientras el estado interno sea CLOSING, no se libera la cuenta ni se permite reactivar esa asignación. Si el conector está desconectado, el cierre espera su reconexión. Las estrategias guardadas permanecen en la biblioteca.

En MFP, desvincular retira la asignación inmediatamente y desactiva sus entradas. Se conserva internamente el seguimiento de las posiciones y órdenes existentes; no se borran sus referencias ni se añaden órdenes nuevas al quitar el vínculo.

## Revisar conexión

**Actualizar estado** comprueba el terminal Python o consulta al EA mediante operaciones de lectura; verifica login, servidor y compatibilidad demo. Un conector Python activo se comprueba mediante su heartbeat. NinjaTrader usa la telemetría reciente del AddOn. Las conexiones MFP se verifican por la API oficial.

Los resultados puntuales de conexión se guardan separados de los snapshots del ejecutor para no reemplazar sus datos de copia. Tener el terminal abierto no garantiza que el EA/AddOn esté comunicándose. Una comprobación puntual no mantiene una conexión permanente ni enciende algoritmos.

## Filtros y eliminación

Los filtros **Conectadas / Sin conexión** son independientes de **Activas / Inactivas**, que describen el estado de ejecución. Una cuenta conectada puede no tener entradas activadas.

**Eliminar cuenta** quita el vínculo de la vista inmediatamente, sin exigir una confirmación previa del cierre del broker. No elimina la cuenta del broker ni las estrategias de la biblioteca. La cuenta se archiva internamente para conservar referencias de operaciones y recuperación. Las asignaciones MT5 pendientes se retiran y siguen el cierre; las copias que usaban esa cuenta como master se pausan. En MFP se archivan las asignaciones y se desactivan las entradas del copiador que utilizaba esa conexión. Las órdenes y posiciones pendientes no se declaran cerradas por el simple hecho de ocultar el vínculo.


## Referencias de comportamiento

Se contrastó el flujo público de alta y conectores con [Cuentas de TradingNote](https://www.tradingnote.co/es/docs/cuentas) y [Proceso de instalación](https://tradingnote.co/es/docs/instalacion). La separación entre selección de portafolio, gestión de riesgo y activación se contrastó con [Portafolios](https://www.tradingnote.co/es/docs/portafolios). La implementación y el diseño siguen los componentes y controles de Stratix.


## Recuperar una conexión MT5

**Ver cuenta → Conexión** conserva StratixURL, AccountID, ExpectedLogin, ExpectedServer y el método elegido aunque el EA esté desconectado.

Desde **Conexión y ajustes** puedes generar una nueva ConnectionKey si quitaste el EA o perdiste la clave anterior. La clave antigua se almacena únicamente como huella y no puede recuperarse. El asistente pausa las entradas y espera a que termine el conector anterior antes de renovar la clave. La URL entregada corresponde a la dirección real de la aplicación.

También puedes elegir **Python local**, indicar la ruta de terminal64.exe y pulsar **Guardar y conectar Python**. Esto conserva el ID de la cuenta, login, servidor, magic numbers, estrategias y cierres pendientes; el ejecutor vuelve a comprobar la identidad del terminal. No se reanudan entradas pausadas. Cancelar el asistente mientras espera impide que continúe con la configuración, aunque el conector anterior ya haya recibido la petición de detenerse.


## Resultados de cuenta y búsqueda

Las tarjetas distinguen PnL realizado y flotante: ganancias en verde, pérdidas en rojo y cero en color neutro. El historial MT5 excluye depósitos/retiros y suma profit, comisión, swap y fees de ejecuciones. Python también calcula win rate y profit factor de posiciones cerradas cuando dispone del historial. NinjaTrader presenta el PnL de sesión informado por el AddOn. Si un proveedor no entrega un dato, se muestra pendiente; no se deduce el profit a partir de depósitos o del balance.

El EA actualizado v1.04 incorpora las consultas de métricas. Para recibir esos datos desde el puente EA hay que reemplazar el EX5 anterior por la nueva compilación; Python no necesita instalar el EA.

El selector de asignación ofrece búsqueda por nombre, ID, símbolo o temporalidad y un navegador de carpetas reales de algoritmos/portafolios. Cuando un filtro oculta la selección anterior se exige elegir otra antes de continuar. Se comparte entre Cuentas y Algoritmos Perps.


## Interpretar el registro del algoritmo

- **ALGORITMO LISTO**: datos y reglas cargados; no acredita una señal ni una orden.
- **SEÑAL BUY/SELL + tipo de entrada**: condiciones cumplidas sobre la vela cerrada. LIMIT/STOP no equivalen a ejecución inmediata a mercado.
- **ORDEN PENDIENTE**: el broker aceptó una orden LIMIT/STOP; aún necesita activarse por precio.
- **EJECUTADA**: envío confirmado por el broker.
- **ENTRADA BLOQUEADA / ORDEN RECHAZADA / ORDEN SIN CONFIRMAR**: el detalle muestra el motivo, sin presentar la señal como ejecución.

El registro y la evaluación incluyen el ID del algoritmo, porque varios algoritmos distintos pueden compartir nombre. Si el EA no soporta un método obligatorio, como daily_pnl para el presupuesto institucional, se pausan las entradas de la asignación y se solicita actualizar el conector. No se reduce ni se elimina la comprobación de riesgo para permitir la operación.


## Exclusividad del conector durante portafolios largos

El conector renueva su exclusividad cada cinco segundos en un heartbeat independiente del cálculo de algoritmos. Un ciclo con muchos algoritmos no debe provocar el vencimiento del plazo de treinta segundos ni el lanzamiento de otro proceso. La renovación solo permite mantener al propietario actual; un proceso que pierde la exclusividad queda bloqueado para enviar órdenes y no la recupera por su cuenta.

La consulta autenticada del EA se registra por separado de la foto completa de la cuenta. Si el EA sigue comunicándose y existe una verificación reciente válida, una foto con más de quince segundos se presenta como **Sincronizando**, conservando su hora real. Las verificaciones del broker y las cotizaciones antes de cada orden siguen siendo obligatorias.


## Spread de ejecución

El ejecutor ya no aplica un spread máximo para bloquear entradas. El ajuste se retiró de la configuración y los valores antiguos guardados se ignoran. Las cotizaciones bid/ask reales siguen siendo las utilizadas para calcular precios y riesgo.
