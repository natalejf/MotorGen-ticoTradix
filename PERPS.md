# Copiador Perps/MT5 en Stratix

La asignación directa admite ahora algoritmos y portafolios, con tamaño por cuenta
y presupuesto institucional. Consulta [Tamaños por cuenta](reports/TAMANOS_POR_CUENTA.md)
para modos, pesos, restricciones y conectores actualizados.

El menú **Perps → Copiador Perps/MT5** integra el roadmap del copiador original, su simulador y la cobertura inversa MFP → MT5. Usa los componentes visuales compartidos con PropPass/RocketPass. Binance no está incluido.

## Arranque y configuración

### Gestor de cuentas y verificación real

El menú **Cuentas Perps** permite crear varias conexiones MFP/MT5, editarlas, verificar cada una y asignarlas al copiador. Para MT5, **Detectar terminal abierto** carga login/servidor y los símbolos disponibles sin enviar operaciones ni habilitar permisos. Para MFP, guarda la clave oficial, verifica para cargar las cuentas, selecciona una cuenta y vuelve a verificar.

**Verificar conexiones** en el copiador ahora realiza un diagnóstico real de solo lectura, aun cuando el plan esté en simulador. El resultado aparece separado de los balances simulados. Crear, verificar y asignar conexiones conserva el modo del plan y no enciende el controlador.

Con **Copiar entradas manuales** y simulador encendido, el controlador espera los botones Long/Short; no abre operaciones por una señal EMA inventada. El modo **Balanza automática** es el que utiliza EMA.

Las conexiones MFP son independientes de MT5. El menú **Algoritmos Perps** permite asignar estrategias guardadas a estas conexiones y evaluar señales con el feed oficial, sin pasar por MT5 o NinjaTrader. Si la biblioteca no contiene el algoritmo, también se ofrecen las especificaciones conservadas en sus sesiones de ejecución.

La asignación comienza apagada y en observación. **Evaluar ahora** consulta velas cerradas y no envía órdenes. Live requiere cuenta accesible seleccionada, comprobaciones de política y un perfil compatible: entradas MARKET, salidas ATR clásica/pips/porcentaje y riesgo monetario. Se bloquean trailing, breakeven, órdenes pendientes y demás reglas que todavía no tengan equivalencia implementada. Los controles de PropPass/RocketPass de Futuros conservan su ejecución NinjaTrader: sus estrategias nativas aún no están portadas a MFP.

El ejecutor persiste la decisión y el identificador de orden antes del envío. Ante una respuesta incierta se apaga y exige reconciliación; no reintenta a ciegas. SL/TP residen en MFP; pausar detiene entradas y conserva las protecciones. No compartas una cuenta asignada con otro ejecutor. El control local impide reservarla simultáneamente para el copiador y otro algoritmo, pero no puede impedir operaciones externas.

Las claves se guardan cifradas mediante Windows DPAPI en archivos locales excluidos de Git. Un reinicio deja las asignaciones apagadas. La comprobación real realizada el 1 de diciembre de 2026 autenticó la API y recibió 999 velas cerradas del mercado NAS100, pero devolvió **cero cuentas accesibles**. No se enviaron órdenes. La ejecución financiera todavía necesita validación integral sobre una cuenta habilitada.

1. Instala las dependencias de `requirements.txt` y abre Stratix con el lanzador habitual. MT5 y el servidor Stratix deben ejecutarse en el mismo Windows. El control de este módulo está limitado al navegador local; no constituye un puente remoto autenticado para una web alojada en otro equipo.
2. Abre **Conexiones y plan**. Comienza con **Simulador** y comprueba las dos direcciones, el historial y el roadmap. El simulador muestra resultados teóricos.
3. Para probar la integración externa, utiliza una clave MFP `fp_test_` y una cuenta demo MT5 hedging denominada en USD. Aunque MFP sea sandbox, seleccionar **Live** envía operaciones al terminal MT5 configurado: utiliza una cuenta demo.
4. Configura clave MFP, login MT5, servidor y los símbolos exactos. Guarda y verifica conexiones para cargar las cuentas MFP; selecciona explícitamente una cuenta y guarda de nuevo. Un campo de clave vacío conserva la existente.
5. Ajusta las reglas a tu cuenta real. Las ventanas de noticias son manuales, no un calendario conectado. La política oficial MFP se consulta antes de nuevas aperturas.
6. Elige **Copiar entradas manuales** para cubrir nuevas posiciones del mercado MFP seleccionado. Enciende sin posiciones MFP abiertas en ese mercado. El tamaño MT5 se escala según el notional observado y la proporción del roadmap. Las distancias SL/TP MT5 derivan del plan; no replica modificaciones posteriores de órdenes TP/SL de MFP.
7. **Balanza automática** calcula la señal EMA MT5 y abre primero MFP, espera confirmación del fill y después abre MT5. Los botones Long/Short disparan un par desde la web. Las dos plataformas no ofrecen una transacción atómica conjunta: existe un intervalo de exposición entre patas.

**Apagar entradas** conserva la supervisión del par abierto. **Cerrar par del copiador** cierra únicamente el ID de posición MFP y el ticket MT5 registrados. Requiere confirmación de ambas plataformas antes de borrar el par del seguimiento. Si una pata cierra por SL/TP, se intenta cerrar la otra. El proceso debe permanecer ejecutándose para esa supervisión; los SL/TP MT5 siguen en el broker.

## Recuperación y límites

- La ejecución se serializa entre web y controlador. Un bloqueo de archivo evita dos controladores sobre el mismo estado. El arranque siempre deja nuevas entradas apagadas.
- Antes de enviar órdenes se guarda un diario atómico en `data/perps/state.json`. Los timeouts no se reintentan a ciegas. Las órdenes MFP usan un `client_order_id` persistido y una clave de idempotencia estable.
- Un cambio del tamaño/dirección MFP pausa nuevas entradas para revisión; no implementa todavía ampliaciones ni cierres parciales automáticos de la cobertura. Las posiciones y protecciones existentes se conservan.
- Ante respuesta incierta revisa **Registro**, busca la orden por `client_order_id` en MFP y por el comentario `stx-…`/magic en MT5. Resuelve la exposición en las plataformas, o reintenta **Cerrar par** si está registrado. Después usa **Verificar reconciliación**: solo libera el bloqueo cuando ambas plataformas confirman que no quedan posiciones/órdenes del copiador y la orden MFP conocida tiene estado terminal. No borres el archivo de estado para forzar un reintento.
- Una orden MFP que nunca aparece después de un timeout conserva el bloqueo. Requiere investigación con la plataforma; no se asume automáticamente que falló.
- Las cuentas MT5 netting se rechazan para evitar mezclar posiciones de otros sistemas. Se verifican login, servidor, USD, permisos, tick, volumen, stops, riesgo por `order_calc_profit` y `order_check`.
- El resultado live procede de las plataformas; no se asigna un TP/SL teórico según el beneficio de la otra pata. Las transiciones a fondeada y retiros requieren confirmación del usuario. Los costos, slippage, diferencias entre cotizaciones y funding hacen que el roadmap sea una proyección.
- La API key se protege con Windows DPAPI en `data/perps/state.key`, o se obtiene de `STRATIX_MFP_API_KEY`. No aparece en respuestas, estado JSON ni Git. Los archivos de `data/perps/` están ignorados. El módulo no importa credenciales ni el estado operativo del proyecto original.

## Fuentes contrastadas el 1 de diciembre de 2026

- [MFP: quickstart y recuperación de órdenes](https://myfundedperpetuals.com/blog/the-myfundedperps-api-quickstart-keys-and-your-first-programmatic-order)
- [MFP: referencia y catálogo de documentación](https://docs.myfundedperpetuals.com/llms.txt)
- [MFP: creación de órdenes](https://docs.myfundedperpetuals.com/api-reference/orders/place-a-standard-or-advanced-order)
- [MFP: cerrar una posición concreta](https://docs.myfundedperpetuals.com/api-reference/positions/close-part-or-all-of-a-position)
- [MFP: política efectiva de cuenta](https://docs.myfundedperpetuals.com/api-reference/accounts/get-effective-account-trading-policy)
- [MT5: order_check](https://www.mql5.com/en/docs/python_metatrader5/mt5ordercheck_py)
- [MT5: order_send](https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py)

La API MFP es beta. Las pruebas automatizadas usan respuestas simuladas; no certifican la ejecución con una cuenta externa. Antes de usar capital real hace falta validar el ciclo completo con MFP sandbox + MT5 demo, incluyendo desconexión, rechazo, cierre y reinicio.

## Validación local

`python -m pytest test_perps.py -q`

También se verificó visualmente el menú, las conexiones simuladas, apertura, niveles espejo, cierre simulado e historial desde el navegador de Stratix.
