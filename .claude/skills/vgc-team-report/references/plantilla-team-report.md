# Plantilla del bloque `team-report`

El bloque lleva exactamente estos encabezados `##`, en este orden. Cada cálculo usa la notación de `estilo.md` y cita un escenario presente en el JSON. Si no hay partidas de la composición, «Récord» dice n=0 y no atribuye resultados de otro equipo.

## Resumen
Tesis frente al meta con frecuencia; plan de victoria como frase falsable: «busca [estado favorable] durante [ventana de turnos] con [habilitador] para que [convertidor] produzca [ventaja verificable]; si lo bloquea [counter principal], cambia a [modo alternativo]» (si no se puede ejecutar con un cuarteto legal, el equipo no está terminado); veredicto; Mega principal y secundaria; tres riesgos.

## Construcción del equipo
Núcleo inicial, incorporación razonada de cada pieza, pruebas y descartes documentados. No inventes iteraciones.

## Las piezas
Una `### <especie resuelta>` por miembro. Set y rol; objeto, habilidad y **cada movimiento** con motivo y alternativa descartada. Tabla `stat | umbral | amenaza (frecuencia) | cumple`. Sobrante entre umbrales detectados; alternativa de reparto si cumple criterios. Al menos dos líneas `- Ofensivo:` y dos `- Defensivo:` auditables por miembro. Autocrítica concreta.

## Sinergias
Matriz de tipos resumida, debilidades compartidas, cobertura que falta, control de velocidad y campo.

## Interacciones de habilidades y de campo
Banderas del JSON con frecuencia, condición y decisión concreta.

## Velocidad
Tabla frente a amenazas: velocidad propia y rival, normal, Tailwind propio/rival y Trick Room. Empates explícitos.

## Enfrentamientos por arquetipo
Tabla de al menos ocho filas: arquetipo y frecuencia | lead | atrás | Mega | turno 1 | condición de victoria | peligro.

## Planes de partida
Tres a cinco `### Plan <arquetipo>`. Cada uno tiene Turno 1, Turno 2, Turno 3, cierre, rama si Protect/cambio y un cálculo auditado.

## Mega principal y secundaria
Regla de preview, amenazas en desventaja clara de la principal, cobertura verificable de la secundaria y límites. Incluye cálculos.

## Récord
Si n>0: total, leads, Megas, cortes por amenaza, tabla de partidas con fecha, rival, equipo, transformaciones, resultado, turnos, forfeit y replay; partidas clave. Si n=0, dilo sin inventar recorrido.

## Riesgos y huecos
Amenazas sin respuesta, dependencias frágiles y `engine_gaps` con celdas afectadas.

## Qué cambiaría el informe
Condiciones del meta que invalidarían la tesis y métricas de siguientes partidas.

## Fuentes y supuestos
Fechas de META.json y STATS.json, ventana, n, sets rivales asumidos y fuente, versión de script, límites de cálculo.
Línea de estado: `Validación: legal=<sí|no|no ejecutada> · cálculos=<n del motor, n pendientes> · partidas n=<n>`. «No ejecutada» nunca equivale a «superada».
