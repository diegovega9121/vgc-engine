---
name: vgc-team-report
description: >-
  Escribe un team report de nivel competitivo dentro del archivo .md del equipo: tesis frente al meta, función y justificación de cada pieza con repartos derivados de umbrales, cálculos del motor, interacciones de habilidades, enfrentamientos por arquetipo, planes de partida, regla de Mega principal y secundaria y récord real. Úsala cuando el usuario diga "haz un team report", "analiza este equipo", "evalúa sinergias y matchups" o señale un equipo de la carpeta de equipos.
---

# Informe competitivo de un equipo

Esta skill es independiente de `vgc-replays`. Lee `references/criterios.md`, `references/interacciones.md`, `references/estilo.md` y `references/plantilla-team-report.md`. Ejecuta comandos desde la raíz, con `python -X utf8`; los scripts temporales van fuera del repositorio.

1. Lee `data/replay_profiles/<ID>.json` y localiza el `.md` en `teams_dir`. Si el usuario solo pega un paste, pide el nombre, crea primero el archivo del equipo con ese paste y detente antes de generar el informe.
2. Ejecuta `python -X utf8 tools/team_report.py --regulation <ID> --team <ruta.md>`; usa `--threats`, `--threat-source` y `--ladder-window` si cambian la pregunta. Lee el JSON generado en `teams_dir/reports/`. Si `team.validation_errors` no está vacío, informa y detente sin tocar el `.md`.
3. Lee `findings_doc`, `../vgc-replays/references/correcciones-generales.md` y `../vgc-replays/references/interpretacion.md`. Trata los `engine_gaps` y `limitations` del JSON como límites de las conclusiones. Todo set rival de `dominant_sets` está asumido; los movimientos revelados en ladder no prueban un reparto completo.
4. Interpreta amenazas y Megas con `references/criterios.md`. Usa cifras y escenarios del JSON, nunca memoria. Si una mecánica fuera del motor es imprescindible, no la estimes: deja la cifra como «pendiente de motor» y registra el hueco en `findings_doc` con una petición para el agente del repositorio.
5. Redacta en español usando las 13 secciones de `references/plantilla-team-report.md` y la notación de `references/estilo.md`. Distingue «Hecho verificado», «Interpretación» e «Hipótesis». No atribuyas partidas de una composición anterior a esta. Antes de dar el veredicto, pasa `references/revision-adversarial.md`; si dos preguntas críticas no tienen continuación razonable, el veredicto es «requiere revisión».
6. Guarda una copia exacta del `.md` original en un scratchpad **fuera del repositorio**. Inserta o reemplaza únicamente el bloque entre `<!-- team-report:start v=<versión> fecha=<fecha> -->` y `<!-- team-report:end -->`, después del paste y antes de `## Revisión` si no existía. Conserva byte por byte el resto, incluidas las revisiones. Guarda el JSON en `teams_dir/reports/<nombre>.report.json` y comprueba el diff contra la copia.
7. Ejecuta `python -X utf8 tools/team_report.py --regulation <ID> --team <ruta.md> --check <ruta.md>`. Corrige hasta `CHECK: PASS`. Añade a «Huecos» de `findings_doc` solo las mecánicas nuevas que afectaron celdas; preserva sus demás secciones.
8. Responde en español con veredicto en tres líneas, tres peores amenazas, tres interacciones decisivas, cambios de reparto o set que cumplen `criterios.md`, ruta del informe, resultado de `--check` y huecos del motor.

