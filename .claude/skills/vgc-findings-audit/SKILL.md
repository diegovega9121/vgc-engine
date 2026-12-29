---
name: vgc-findings-audit
description: >-
  Audita el documento de hallazgos de la regulación activa contra STATS.json, META.json y el motor: cifras desactualizadas, contradicciones, clasificaciones de tipos, estados obsoletos y cálculos sin marca. Úsala al final de cada análisis de replays (la invoca vgc-replays) o cuando el usuario pida "audita los hallazgos", "revisa si hay errores en el documento".
---

# Auditoría de hallazgos

Trabaja desde la raíz del repositorio. Toma la regulación del usuario o del perfil activo en `data/replay_profiles/`; no infieras cifras de memoria. Lee `references/checklist.md` y `references/criterios.md`.

1. Ejecuta `python -X utf8 tools/findings_audit.py --regulation <ID>` (añade `--doc <ruta>` si corresponde). Lee `<folder>/replays/AUDIT.json` completo, incluidos los casos no verificables. La salida distinta de cero indica errores en el documento, no un fallo de ejecución.
2. Revisa lo que el script no puede decidir: contradicciones entre secciones sobre línea principal, Mega por defecto y preview; abre cada log citado para confirmar la afirmación; compara cálculos repetidos y sus repartos; aplica los umbrales de `../vgc-replays/references/interpretacion.md` a recomendaciones con n<10; resume revisiones antiguas en `## Historial resumido de revisiones` conservando los hechos vigentes. Usa `STATS.json`, `META.json` y el motor como fuentes de números.
3. Corrige el `findings_doc` del perfil. Conserva todas las filas del registro de auditoría y todas las correcciones propias de la regulación. Identifica los supuestos como «asumido» y el origen de cada cálculo de daño. No edites `STATS.json` ni `META.json` para ajustar el documento.
4. Añade o actualiza `## Errores corregidos en esta auditoría (<fecha>)`: cada corrección indica «antes → después» y motivo, con fuente cuando sea necesario.
5. Añade una fila de la revisión actual a `## Registro de auditoría`, con n y récord de `STATS.json.totals`.
6. Vuelve a ejecutar el script. Termina solo con 0 `error` en `AUDIT.json`; comunica los `aviso` pendientes y los casos que requieren verificación humana. Si un error no se puede resolver con la evidencia disponible, explica cuál es y no confirmes el estado de replays.
