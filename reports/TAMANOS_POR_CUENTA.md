# Tamaños por cuenta

Se consultaron las páginas oficiales de [Portafolios](https://tradingnote.co/es/docs/portafolios)
y [Risk Management](https://tradingnote.co/es/docs/risk-management) de TradingNote.
La referencia distingue presupuesto diario compartido, reparto por pesos y
límite por operación. La suma de pesos queda fija al activar. Una cuenta tiene
un único responsable de ejecución; para ejecutar varios algoritmos se agrupan
en un portafolio.

## Opciones y unidades

Stratix ofrece una política por asignación, separada de las señales y salidas.
Los portafolios nuevos proponen modo institucional en el formulario. Las
asignaciones existentes conservan su tamaño hasta una edición explícita.

| Modo | MT5 | NinjaTrader | MFP |
|---|---|---|---|
| Original | Tamaño guardado / presupuesto % del portafolio | Riesgo compatible / presupuesto % del portafolio | Riesgo compatible / presupuesto % del portafolio |
| Riesgo % | Sí | Sí | Sí |
| Riesgo USD | Cuenta USD | Sí | Sí |
| Exposición USD | Cuenta USD y conversión del broker | Precio × valor por punto | Precio × especificación nativa |
| Unidades fijas | Lotes | Contratos enteros | Cantidad nativa del mercado |
| Institucional | Con historial verificable | Con AddOn actualizado | Con cierres confirmados |

Los lotes originales no se convierten en contratos o unidades Perps. Si ese
modelo no tiene equivalencia, se exige un modo explícito. Los perfiles que el
ejecutor ya bloqueaba por falta de soporte continúan bloqueados: esta mejora
no porta salidas o averaging pendientes de implementación.

En modos monetarios, el total indicado se reparte por pesos normalizados. Las
unidades fijas se indican **por instrumento**: no se multiplican por un peso
fraccional para intentar crear medio contrato. Su riesgo queda limitado por la
porción de riesgo de ese algoritmo. Se respeta el máximo por operación (hasta
5% del capital) y los límites del broker. Un tamaño menor que el mínimo se
rechaza; nunca se aumenta automáticamente.

## Presupuesto institucional

Presupuesto diario del algoritmo = NAV diario × porcentaje diario × peso
normalizado. El máximo por operación es por defecto el 50% de ese presupuesto.
La cantidad se reduce cuando queda menos presupuesto y se bloquea si ya no
alcanza el mínimo negociable. Las ganancias no amplían el presupuesto inicial.

El día se define en Nueva York. El NAV se congela al activar y al observar por
primera vez un día nuevo, y sobrevive a pausa/reanudación. MT5 atribuye PnL,
comisión, swap y fees a los IDs de posición propios, incluyendo cierres manuales.
NinjaTrader calcula el PnL de las ejecuciones del instrumento reservado desde
el inicio de la sesión. Un cambio de instancia NT8 en un día ya observado bloquea
el presupuesto institucional hasta el día siguiente, evitando reiniciarlo con
historia incompleta.

MFP conserva un acumulado diario independiente del historial visual de 100
filas. No libera una posición sin PnL y fecha de cierre confirmados. Por
conservadurismo descuenta los importes absolutos de fees y funding reportados.
Si hay historia antigua sin atribución diaria, exige verificarla antes de usar
el presupuesto institucional. Se aplica además el tope diario USD y el límite
de exposición de la asignación.

El riesgo al stop es una estimación. Gaps, deslizamiento, comisiones, funding
o liquidación pueden producir una pérdida superior. Exposición USD y unidades
fijas también se verifican contra el stop efectivo. El apalancamiento MFP se
configura aparte: no multiplica el riesgo elegido.

## Uso

- Desde Ejecutar algoritmo/portafolio se elige MT5 o NT8 y el tamaño de esa
  cuenta. Asignar a Perps/MFP abre su asignación independiente.
- En Algoritmos Perps se seleccionan algoritmos y portafolios. Cada componente
  debe mapearse a un mercado distinto. Los alias que resuelven al mismo mercado
  se rechazan antes de activar. Se guardan apagados, en observación por defecto.
- Para cambiar tamaño MT5/NT8 se pausan entradas y se usa Aplicar tamaño elegido
  o Configuración. Reutilizar una sesión no cambia su tamaño al pulsar Iniciar.
  MFP exige además resolver posiciones y órdenes inciertas antes de editar.
- Pausar un portafolio MFP pausa todas sus entradas. Un resultado de orden
  incierto pausa el conjunto y conserva la reconciliación de esa orden.

## Conectores y verificación

El EA `mt5/Stratix_Connector.mq5` y su EX5 se compilaron con MetaEditor oficial.
El AddOn `ninjatrader/StratixConnector.cs` se regeneró y compiló contra las DLL
instaladas de NinjaTrader. La compilación aislada no instala ni activa el AddOn.
El presupuesto institucional requiere cargar los conectores actualizados;
un conector antiguo no autoriza el cálculo con un historial supuesto.

Se probaron pesos, límites, mínimos, contratos enteros, conversión del broker,
cierres manuales, congelación del NAV, edición pausada, acumulados MFP y pausa
del portafolio tras una respuesta incierta. El selector MFP se revisó en el
navegador sin guardar ni activar órdenes. La clave MFP previamente comprobada
no devolvía cuentas accesibles: queda pendiente validar fills en una cuenta
habilitada. MT5 y NT8 conservan la restricción demo/simulador existente.
