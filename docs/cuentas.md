# Cuentas de Stratix

## Añadir y configurar

En **Cuentas → Añadir cuenta** se elige MetaTrader 5, NinjaTrader 8 o MyFundedPerps. Registrar una conexión no activa algoritmos.

- MT5: cuenta demo hedging, conectada mediante EA o puente Python. El EA utiliza un AccountID y una ConnectionKey por cuenta.
- NinjaTrader: AddOn Stratix, con cuentas Simulator/Playback autorizadas para ejecución. Si falta el AddOn, el selector abre su asistente de conexión.
- Perps: API oficial MFP. Guarda la conexión, verifica la API y selecciona la cuenta detectada desde **Configurar cuenta**. La clave se guarda protegida y no se devuelve al navegador.

El perfil presenta **Licencias y conexiones**, distinguiendo la clave del AddOn NinjaTrader de las conexiones MT5 y MFP. No se crea una licencia comercial MT5 adicional. El acceso Admin existente permanece ilimitado.

## Vincular y desvincular algoritmos o portafolios

Cada tarjeta ofrece seleccionar una fuente guardada y revisar sus símbolos y tamaño. La cuenta elegida queda fija durante esa revisión. En MT5/NT8, el botón final inicia la ejecución demo; en MFP, se conserva el flujo existente que guarda la asignación apagada y permite observación antes de activar live.

En MT5/NT8, **Desvincular** pide confirmar el cierre de las posiciones y la cancelación de órdenes de esa asignación. Mientras el estado sea CLOSING, no se libera la cuenta. Si el conector está desconectado, el cierre espera su reconexión. Las estrategias guardadas permanecen en la biblioteca.

En MFP, pausa primero las entradas. Desvincular requiere que todas las patas estén sin posiciones ni órdenes pendientes de reconciliar. Las posiciones existentes se cierran en MFP y se reconcilian desde **Ver ejecución**. Este flujo no añade un cierre automático nuevo a MFP.

## Revisar conexión

**Actualizar estado** comprueba el terminal Python o consulta al EA mediante operaciones de lectura; verifica login, servidor y compatibilidad demo. Un conector Python activo se comprueba mediante su heartbeat. NinjaTrader usa la telemetría reciente del AddOn. Las conexiones MFP se verifican por la API oficial.

Los resultados puntuales de conexión se guardan separados de los snapshots del ejecutor para no reemplazar sus datos de copia. Tener el terminal abierto no garantiza que el EA/AddOn esté comunicándose. Una comprobación puntual no mantiene una conexión permanente ni enciende algoritmos.

## Filtros y eliminación

Los filtros **Conectadas / Sin conexión** son independientes de **Activas / Inactivas**, que describen el estado de ejecución. Una cuenta conectada puede no tener entradas activadas.

**Eliminar cuenta** quita el vínculo local, no la cuenta del broker. MT5 requiere detener el conector y confirmar la detención de sus asignaciones. NinjaTrader conserva el AddOn y las otras cuentas; la cuenta quitada permanece oculta hasta volver a añadirla, y se bloquea la eliminación si está reservada por Futuros. MFP exige desvincular primero sus algoritmos y detener/reconciliar el copiador si utiliza esa conexión.

## Referencias de comportamiento

Se contrastó el flujo público de alta y conectores con [Cuentas de TradingNote](https://www.tradingnote.co/es/docs/cuentas) y [Proceso de instalación](https://tradingnote.co/es/docs/instalacion). La separación entre selección de portafolio, gestión de riesgo y activación se contrastó con [Portafolios](https://www.tradingnote.co/es/docs/portafolios). La implementación y el diseño siguen los componentes y controles de Stratix.
