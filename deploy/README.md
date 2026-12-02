# Stratix Cloud: laboratorio multiusuario

Esta es una entrada nueva: `backend.cloud.asgi:app`. La aplicación local
`backend.api:app` sigue existiendo para los terminales Windows. **No publiques
el puerto de la API local:** expone controles pensados para un único equipo.
Cloud no monta esas rutas ni importa sus licencias, claves o cuentas.

## Qué incluye

- Acceso por correo y contraseña, hash Argon2id, cookie HttpOnly/SameSite y
  Secure en producción, CSRF, origen/Host permitidos y revocación de sesiones.
- Admin/Usuario; el administrador crea accesos, entrega una clave temporal,
  cambia roles, restablece contraseñas y deshabilita cuentas. La contraseña
  temporal exige cambio. No hay registro público ni envío de correos automático.
- Biblioteca y portafolios aislados por `user_id` en cada consulta de datos.
- Cola PostgreSQL persistente. Los workers reclaman filas con `SKIP LOCKED`.
  Cada trabajo se ejecuta en su propio proceso; no se comparte el singleton
  del motor entre usuarios ni se ejecuta código enviado por el navegador.
- Generación con el mismo esquema y motor del programa local; retest de
  robustez y exploración de portafolios en segundo plano.
- Interfaz propia del laboratorio Cloud con la identidad visual Stratix.
  No sustituye todavía todas las pantallas del programa Windows.

La ejecución remota de MT5/NinjaTrader/MFP está **deshabilitada en esta entrada**.
El siguiente módulo será el agente Windows con emparejamiento y autorización
por usuario. No se enrutan comandos a los terminales a través de una API pública
sin ese protocolo. El editor de código local tampoco está publicado.

## Planes y cupos

La migración 2 agrega planes, suscripciones y un registro de consumos sin borrar
usuarios, bibliotecas ni trabajos anteriores. Haz backup antes de actualizar;
las búsquedas antiguas no se cobran retroactivamente. Web y workers deben usar
la misma versión. Se conservan los planes editados al reiniciar.

Admin queda exento de cupos comerciales, descanso y límites de biblioteca.
El programa local no importa este control de suscripciones. En Cloud siguen
vigentes las protecciones técnicas de duración, tamaño y capacidad del servidor.

Planes iniciales editables desde **Planes** (no son precios ni cobros automáticos):

| Plan | Período | Búsquedas | Retests | Exploración de portafolios | Simultáneos por usuario | Minutos por trabajo | Descanso |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Free | Mes | 3 | 1 | 1 | 1 | 5 | 10 min |
| Starter | Semana | 15 | 10 | 5 | 1 | 20 | 10 min |
| Pro | Semana | 30 | 20 | 10 | 2 | 30 | 5 min |
| Elite | Semana | 60 | 40 | 20 | 3 | 30 | 0 min |

Una búsqueda es una ejecución completa, no una generación genética ni un algoritmo
aceptado. El retest descuenta un crédito por algoritmo seleccionado. La validación
activada dentro de una exploración está incluida en su sesión y duración máxima.
El crédito se reserva al enviar; se consume al iniciar. Cancelar antes de iniciar,
un fallo del proceso o una interrupción del worker devuelve la reserva. Cancelar
después de iniciar o alcanzar la duración máxima consume el crédito. Si un lote
de retests devuelve resultados parciales, consume los créditos del lote completo.

Semanas: lunes 00:00 UTC; meses: día 1 00:00 UTC. El consumo se asigna al período
en que se envió el trabajo; no se acumulan créditos. Cambiar de plan no borra el
registro de consumo. Al vencer se aplica Free; las bibliotecas existentes siguen
visibles y editables, pero no se pueden crear elementos sobre el nuevo límite.
Los trabajos ya iniciados conservan su duración asignada; las reservas pendientes
se vuelven a verificar antes de arrancar. Las sesiones de cuentas deshabilitadas
se revocan, se cancelan sus reservas y se solicita detener sus trabajos activos.

Desde **Usuarios**, Admin asigna plan y vencimiento y consulta el consumo.
Desde **Mi plan y consumo**, cada usuario ve saldo, reservas, renovación y descanso.
La asignación es manual: todavía no hay pasarela de pagos ni facturación automática.

La simultaneidad por suscripción no crea recursos físicos. `STRATIX_WORKER_SLOTS`
admite 1–32 procesos por worker (permite configurar 10 usuarios calculando a la vez);
ajusta también `STRATIX_WORKER_CPU_LIMIT` y `STRATIX_WORKER_MEMORY_LIMIT` después de
medir RAM/CPU con tus históricos. El valor inicial sigue siendo 1: no habilites diez
procesos en un VPS pequeño. Varias réplicas comparten PostgreSQL y respetan el límite
de cada usuario. Si todos los slots están ocupados existe una espera por capacidad.
No se ha implementado aprovisionamiento automático de máquinas de un proveedor;
este módulo no promete diez búsquedas rápidas ni contrata servicios cloud.

## Capacidad inicial

Linux x86-64, Docker Engine y Docker Compose v2. Punto de partida: 4 vCPU,
8 GB RAM; ampliar para más concurrencia. El compose limita web, base de datos
y worker por separado. Por defecto hay un slot de cálculo y máximo 30 minutos
por trabajo; cada usuario puede tener hasta tres trabajos pendientes/activos.
No se promete una cantidad fija de algoritmos por segundo: depende del histórico,
las reglas y los validadores activados.

1. Clona el repositorio en el VPS.
2. Copia `deploy/.env.example` a `.env.cloud` en la raíz. Configura la URL HTTPS
   exacta y dos secretos diferentes. Para evitar caracteres reservados en la URL
   PostgreSQL, genera cada secreto con `python -c "import secrets; print(secrets.token_hex(32))"`.
   No subas `.env.cloud` a Git ni lo pegues en un chat. Restringe sus permisos.
3. Ejecuta:

```sh
docker compose --env-file .env.cloud -f compose.cloud.yml up -d --build
docker compose --env-file .env.cloud -f compose.cloud.yml exec web \
  python -m backend.cloud.cli create-admin --email TU_CORREO --name Admin
```

La contraseña inicial se solicita sin mostrarse. Entra en `/login`; luego crea
los usuarios desde el panel. Cloud no reutiliza la licencia Admin del programa
local ni tiene una contraseña predeterminada.

Si pierdes el acceso del único administrador, entra por SSH al servidor y ejecuta
`docker compose --env-file .env.cloud -f compose.cloud.yml exec web python -m backend.cloud.cli reset-password --email TU_CORREO`.
La consola solicita una contraseña temporal sin mostrarla, revoca las sesiones
y obliga a cambiarla al iniciar sesión. No hay una ruta pública de recuperación.

4. Configura HTTPS con el proxy de Coolify o Caddy (`deploy/Caddyfile` como
   ejemplo). El servicio escucha en el puerto interno 8000. En instalación
   manual, el puerto publicado solo escucha en `127.0.0.1:8800`. PostgreSQL no
   publica ningún puerto al exterior. En Coolify asigna el dominio al servicio
   `web`, puerto 8000, y conserva los volúmenes de Postgres e históricos.
5. Comprueba `/health/live`, `/health/ready` y el estado Worker online del panel.
   Readiness comprueba la base de datos; el panel indica por separado si hay
   un worker con heartbeat reciente.

## Históricos

El Dockerfile no incluye tus archivos privados ni los datos del PC. La generación
exige el paquete `stratix_package`; no sustituye silenciosamente los años que
faltan por Yahoo. Puedes transferir el paquete público ya preparado y copiarlo
al volumen del worker:

```sh
docker compose --env-file .env.cloud -f compose.cloud.yml cp \
  data/history/stratix_package worker:/srv/history/
docker compose --env-file .env.cloud -f compose.cloud.yml exec --user root worker \
  chown -R 10001:10001 /srv/history
```

Alternativa: ejecutar el importador existente dentro del contenedor worker:

```sh
docker compose --env-file .env.cloud -f compose.cloud.yml exec worker \
  python -m backend.verified_history --download
```

La descarga puede tardar bastante; debe hacerla el administrador. Los históricos
son compartidos, pero las estrategias, resultados y trabajos son privados.
No copies `data/perps`, contraseñas, la base local ni claves de terminales al
volumen público de históricos.

### OHLCV verificado y mantenimiento diario

La base activa exige una ventana de al menos diez años naturales por instrumento.
El constructor descarga y verifica Dukascopy para Forex, metales e índices CFD;
Bitstamp para BTCUSD. Si el archivo directo está incompleto, admite como fuente
primaria el espejo Dukascopy de ForexSB cuando su serie OHLCV completa supera los
diez años y pasa la auditoría. Cada instrumento conserva una sola fuente coherente;
las otras se usan para contraste, sin pegar sus volúmenes a precios de otra fuente. Se rechazó la
transformación `max(1, volume)` encontrada en un descargador externo. HistData no
se usa para completar volumen faltante. En Forex, el volumen es el publicado por
el proveedor (suma de volúmenes de mejores precios de sus ticks); no representa
el total negociado en todo el mercado Forex. El espejo se identifica como
`forexsb_provider_volume`, sin afirmar que su escala sea idéntica al archivo directo.
BTC conserva volumen de su exchange. No se cambia de escala/fuente durante el
mantenimiento diario: las series del espejo se renuevan desde ese mismo espejo.

Cada manifest incluye la fuente, el tipo de volumen, conteo de meses/velas,
ceros originales, huecos mayores a 72 horas, comparación de precios y hashes.
Las sesiones cerradas y festivos pueden producir huecos; no se insertan velas ni
se inventa volumen. Una discrepancia relevante o un mes faltante bloquea la
publicación de ese instrumento. El rango solicitado por un backtest no se recorta
automáticamente para esconder volumen ausente. Los algoritmos nuevos guardan su
rango de investigación y el retest lo respeta.

`python -m backend.verified_history --download` prepara o reanuda las fuentes y
publica las verificadas. `data/history/verified-history.json` conserva el informe
por par. No hace falta instalar ni ejecutar código de los repositorios comparados.

El servicio Compose `history` actualiza a partir de las **03:00 UTC**, con reintento
horario si la descarga falla. En Windows el mismo mantenimiento arranca con la
API local; requiere reiniciar la instancia para cargar el código nuevo y mantener
el programa encendido. `STRATIX_HISTORY_AUTO_UPDATE=0` deshabilita el arranque local.
BTC se actualiza por Bitstamp; no se mezcla con cotizaciones de otro proveedor.

Solo se elimina el tramo antiguo después de completar y validar los nuevos datos.
Se mantiene una ventana móvil de diez años en la base verificada, no un peso exacto
en bytes: sesiones, compresión y años bisiestos hacen variar ligeramente el tamaño.
H1/H4/D1 se publican como una revisión coherente mediante manifest atómico; se
conservan dos revisiones y se purgan cachés fuera de ventana. Los lectores antiguos
deben reiniciarse para utilizar las rutas de revisiones. Un fallo de descarga o
escritura conserva la última revisión válida.

Fuentes: [IBar de Dukascopy](https://www.dukascopy.com/client/javadoc/com/dukascopy/api/IBar.html),
[exportador oficial](https://www.dukascopy.com/api/data/get/historical-data-export),
[repositorio contrastado](https://github.com/yllvar/fx-historical-data),
[otra implementación de acceso a Dukascopy](https://github.com/tomas-charvat/Dukascopy_downloader).

### Referencia de alojamiento revisada el 2 de diciembre de 2026

DonWeb, 4 vCPU/16 GB/200 GB: ARS 43.817 por mes o ARS 338.019 por un año, con
IVA según el configurador consultado. Hostinger KVM 4 con esos recursos: ARS
24.199/mes equivalente al contratar 24 meses, sin IVA. DonWeb, 8 vCPU/32 GB/400 GB:
ARS 85.823 mensual o ARS 662.063 anual con IVA; Hostinger KVM 8: ARS 48.299/mes
equivalente con 24 meses, sin IVA. Son cotizaciones promocionales, no precios
garantizados de renovación. No se contrató ningún servicio. Confirmar en el carrito
duración de descuentos, impuestos y política de CPU sostenida antes de comprar.

## Actualizaciones y trabajos activos

Conecta el repositorio a Coolify y configura despliegues de commits revisados.
La web y el worker son servicios distintos: actualizar solo la web no interrumpe
los cálculos del worker. Si actualizas también el worker, espera a que quede libre
o acepta la interrupción de los trabajos activos. No equivale a una ejecución
transparente durante cualquier reinicio.

La cola sobrevive a los reinicios. Un trabajo activo cuyo worker desaparece se
marca INTERRUPTED; no se marca aprobado ni se repite a ciegas. Se conservan los
últimos resultados publicados. Cancelar o llegar al límite de tiempo conserva
resultados parciales, claramente diferenciados de un trabajo terminado.

Los gráficos de candidatos pueden muestrearse para visualización. Las métricas
se calculan sobre el histórico completo seleccionado. La exploración de portafolios
reutiliza los cálculos existentes; sus estimaciones agregadas no reemplazan el
retest de cada algoritmo ni son resultados de ejecución real.
Cada búsqueda Cloud de combinaciones se limita a 100 tandas o 60 segundos,
además del límite general del worker; no queda explorando indefinidamente.

Las migraciones tienen versión; antes de cambios de esquema haz backup y prueba
la restauración. Volver a un contenedor anterior no revierte automáticamente
una migración de base de datos.

## Backups y verificaciones de despliegue

`deploy/backup-cloud.sh /ruta/privada/de/backups` exporta PostgreSQL sin incluir
el `.env` en el archivo. Conserva además una copia cifrada de los secretos fuera
del servidor. Los históricos se pueden volver a transferir. Los logs de cada
trabajo están en el volumen privado; no se publican como archivos estáticos.
Prueba una restauración antes de admitir usuarios reales.

Pruebas locales:

```sh
pip install -r requirements-cloud.txt
python -m pytest -q test_cloud_security.py test_cloud_worker.py test_cloud_plans.py
```

Prueba PostgreSQL en una base **vacía y descartable**, separada de producción:

```sh
STRATIX_TEST_POSTGRES=postgresql://.../stratix_test python -m pytest -q test_cloud_postgres.py
```

Esta prueba no se ejecuta sin esa variable. La prueba con SQLite es para desarrollo
y no sustituye verificar PostgreSQL, Docker, HTTPS, backups y límites en el VPS
elegido. No cambies producción a SQLite para evitar esa comprobación.
