# Visibilidad de descubrimientos — 2026-12-03

La ejecución inicial había evaluado 6326 combinaciones sin aprobados: todas fallaban DSR. El motor descartaba incluso los candidatos que cumplían los demás filtros, impidiendo revisar sus reglas y operaciones.

Ahora se conserva un conjunto limitado de candidatos «En estudio» que fallan únicamente DSR. Pueden analizarse con su historial completo, pero no guardarse ni enviarse a ejecución o portfolios como aprobados. Los umbrales de clasificación no se redujeron. Las hipótesis repetidas por elitismo se cuentan una sola vez para DSR; los descubrimientos retenidos se reclasifican al actualizar el presupuesto de pruebas. Las sesiones mantienen su estado de clasificación.

## Prueba real por API local

- 650 evaluaciones, 547 hipótesis únicas.
- 3 candidatos en estudio; 0 aprobados.
- Un candidato consultado devuelve sus 135 operaciones completas y 722 puntos de curva de equity.
- Motor detenido al terminar; los tres candidatos quedaron en memoria para revisión.
- Evidencia: `before.json`, `api_config.json`, `visible_candidates.json`, `selected_candidate.json` y `verified.json`.

El renderizador del repositorio también se probó fuera del navegador con esos tres registros reales: muestra las tres tarjetas, permite abrir análisis y desactiva guardar. Véase `render_verified.json`. Se añadieron pruebas de clasificación, deduplicación, sesiones, API y acciones de interfaz.

## Revisión en la aplicación

Actualizar con Ctrl+F5 y abrir Resultados. En «Mostrar», elegir «Todos los descubrimientos» o «En estudio». Los filtros de robustez siguen exigiendo las validaciones correspondientes; existe una acción explícita para consultar los candidatos en estudio si esos filtros los ocultan.

Estos resultados son del modelo histórico OHLC, sin certificación de ejecución en broker. La curva está muestreada para presentación; el registro de operaciones consultado está completo. No se modificaron asignaciones ni se enviaron órdenes a cuentas.

La comprobación visual de la pestaña quedó pendiente: la revisión automática del navegador denegó el acceso por límite de uso. La verificación por API y el renderizado local no sustituyen esa revisión visual.
