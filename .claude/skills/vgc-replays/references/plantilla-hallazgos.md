# Plantilla del documento maestro (`findings_doc`)

Un documento por regulación, en `<folder>/HALLAZGOS.md`. Secciones fijas y en este orden. Todas las cifras
salen de `STATS.json` (o `META.json` / motor) de la sesión; cada cifra lleva su n.

```markdown
# Hallazgos — <regulation_id>

> Último análisis: <AAAA-MM-DD> · n analizado: <totals.n> · récord: <w>-<l> · nuevas en esta revisión: <new.n>
> Fuente: tools/replay_stats.py (STATS.json de <folder>/replays/). Estado confirmado: sí/no.

## Récord por día
<tabla de metrics.all.by_day>

## Composiciones
<tabla con marcas (n<10)/(n<3); destacar la línea principal si n≥15>

## Transformaciones (<transformation del perfil>)
<récord por opción, incluida "ninguna"; si hay --team, por opción dentro del equipo actual>

## Bring
<entró vs. estaba y no entró; recordar que no son los elegidos en preview>

## Meta
<ladder propio: especies y transformaciones rivales más frecuentes; si corrió vgc-meta, contraste con fuentes externas>

## Derrotas recientes
<derrotas nuevas: rival, turnos, forfeit, rasgos comunes ≥50 %>

## Recomendaciones vigentes
<línea principal, regla de preview, cambios de set con número, qué medir>

## Huecos
<mecánicas que faltan en el motor, especies sin alias, datos que faltan>

## Correcciones de la regulación
<correcciones del usuario propias de esta regulación; no borrar>

## Historial resumido de revisiones
<hechos antiguos que siguen siendo válidos, con fecha y contexto; cifras superadas fuera de recomendaciones vigentes>

## Errores corregidos en esta auditoría (<AAAA-MM-DD>)
<cada corrección: antes → después y motivo; indicar fuente cuando corresponda>

## Registro de auditoría
| Fecha | n | Récord | Cambios en este documento |
|---|---|---|---|
<una fila por revisión; nunca borrar filas anteriores>
```
