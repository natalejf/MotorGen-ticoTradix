# Guardado y biblioteca

Cancelar, cerrar o dejar vacío el diálogo de guardado ya no envía solicitudes de persistencia. Se aplica a estrategias individuales, lotes de estrategias, portafolios individuales y lotes de portafolios.

Las vistas de resultados, bibliotecas, carpetas, selección de componentes de portafolio y retest permiten elegir de tres a seis tarjetas por fila. La preferencia se guarda por vista; pantallas pequeñas reducen columnas. Las carpetas permiten renombrar y ordenar por nombre o cantidad. Renombrar mueve el directorio sin reescribir JSON ni historiales; la lectura deriva la carpeta de la ubicación actual. Se rechazan colisiones y nombres fuera de la biblioteca.

Validación: 17 pruebas JavaScript aprobadas (cancelación/aceptación, densidad persistida, orden y renombrado); 4 pruebas Python aprobadas (integridad de 1500 operaciones, ambas bibliotecas, colisiones, rutas y API). Sintaxis JS/Python y diff comprobados.

# Revisión de MT5, 3 de diciembre, aproximadamente 14:18 Argentina

Inspección en modo lectura del log Experts y de SQLite. No se enviaron órdenes ni se modificaron cuentas o asignaciones.

- Cuenta demo Exness: portafolio activo de 15 estrategias; 14 H4 y una M15.
- Las 15 evaluaciones actuales figuran WAITING_SIGNAL, buy=false y sell=false. La M15 evaluó nuevamente la vela cerrada de las 17:00 UTC a las 14:15 Argentina.
- Comunicación EA reciente (menos de un segundo en la última muestra), autorización exclusiva del mismo ejecutor renovada y snapshot verificado sin error. Cero posiciones en el último snapshot.
- No aparecen errores, entradas bloqueadas ni órdenes rechazadas desde el inicio actual del portafolio, alrededor de las 14:06.
- Antes de ese inicio hay relanzamientos repetidos, una desconexión HTTP y una lectura bars sin respuesta. AutoTrading fue deshabilitado a las 14:04 y habilitado a las 14:05. No hubo nuevos relanzamientos entre ese reinicio y la inspección.

Esto confirma conexión y evaluación actuales; al no haberse producido una señal desde el reinicio, no confirma todavía una ejecución completa de entrada y salida del portafolio actual. Los horarios de velas registrados son distintos de la hora local del log y deben interpretarse según la fuente del dato.

Los cambios de biblioteca requieren recargar el frontend y cargar la nueva versión del servidor para la ruta de renombrado. Durante esta revisión no se reinició el servidor ni el conector que opera la cuenta.
