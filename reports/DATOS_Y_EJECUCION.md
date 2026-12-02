# Datos y contrato de ejecución

## Paquete histórico 2006–2025

La descarga local reúne 17 activos y H1/H4/D1. EURUSD, GBPUSD, USDJPY,
AUDUSD, USDCAD, USDCHF, NZDUSD, EURJPY, GBPJPY, EURGBP y AUDJPY cubren
2006–2025, con aproximadamente 124.600 velas H1 por par.
XAUUSD comienza en 2009, XAGUSD en 2011, NASDAQ/US30/SPXUSD en 2013 y BTCUSD
en 2016. No se inventan años faltantes. El inventario adjunto registra fechas,
filas, fuentes y SHA256 de cada archivo. Las tres temporalidades ocupan 63,11 MB.

Referencias públicas:

- [HistData / FX-1-Minute-Data](https://github.com/philipperemy/FX-1-Minute-Data)
- [ForexSB / fx-historical-data](https://github.com/yllvar/fx-historical-data)
- [Dukascopy / dukascopy-node](https://github.com/Leo4815162342/dukascopy-node)

El importador propio descarga datos públicos sin ejecutar estos repositorios.
Combina el archivo nativo Dukascopy, el espejo ForexSB y años HistData;
BTC conserva Bitstamp como fuente nativa. Cada vela H1 mantiene procedencia.
HistData usa EST fijo UTC−5; H4/D1 se agregan en UTC. Se comparan solapamientos
antes de mezclar: HistData de plata quedó en cuarentena por discrepancias y
el CFD BTC de ForexSB no se mezcló con el spot Bitstamp.
No se rellenan fines de semana ni se inventa volumen. Las estrategias que
requieren volumen se bloquean sobre series con volumen no disponible.

Este es un paquete de investigación fijo hasta diciembre de 2025. El botón de
construcción reconstruye esta ventana; no promete actualización a 2026.
Los archivos grandes están en `data/history/stratix_package`, excluidos de Git.
Un activo completo de este paquete es la fuente predeterminada; las estrategias
que ya guardaban otra fuente conservan esa selección.

## Velas cerradas y ejecución

El contrato admitido es `bar_close_next_open`: las reglas se evalúan una vez
cerrada la vela y la entrada usa la siguiente cotización disponible. Es una
modalidad habitual también en MQL5 y NinjaScript; esos lenguajes permiten
otros modelos, por lo que no existe equivalencia automática con cualquier EA.
La evaluación intrabar requiere un modelo explícito y datos de ticks, y se rechaza
si se solicita en este contrato.

Se corrigió el uso anticipado del ATR y del swing de la vela de entrada en el
backtest. También se unificó la disponibilidad de las confirmaciones de una
temporalidad superior al cierre de esa vela. MT5/NinjaTrader exponen ahora
la última evaluación para distinguir espera de señal de falta de datos.
Los resultados históricos anteriores necesitan recalcularse tras estas correcciones.

Compartir reglas no garantiza fills idénticos: sesiones del broker, límites H4/D1,
spread, deslizamiento y feed influyen. El backtest OHLC tampoco reconstruye
el recorrido exacto dentro de una vela. El adaptador MFP bloquea reglas no
soportadas antes de habilitar órdenes; observar señales no certifica ejecución live.
