---
name: vgc-meta
description: Contrasta el meta externo (top cut de torneos, réplicas de Victory Road, pastes de VGCPastes, equipos destacados) de la regulación activa con el ladder propio del usuario. Úsala cuando haya archivos nuevos en el meta_dir del perfil, cuando el usuario pida "contrasta con el meta", "qué se está usando", "amenazas nuevas", o cuando la skill vgc-replays la invoque en su paso 5.
---

# Contraste con el meta externo

Los números salen de `tools/meta_stats.py` (`META.json` / `META.md` en `meta_dir`). No cuentes a mano.
Reglas de interpretación: `.claude/skills/vgc-replays/references/interpretacion.md`.

## 1. Datos
```
python -X utf8 tools/meta_stats.py --regulation <ID>
```
- Si antes corre `vgc-replays`, `STATS.json` ya existe y `META.md` incluye el contraste con el ladder.
- Actualizar fuentes (solo si el usuario lo pide; necesitan red y se ejecutan en esta máquina):
  `tools/scrape_meta_teams.py`, `tools/scrape_victory_road_teams.py`, `tools/scrape_vgcpaste_teams.py`. Un archivo re-scrapeado puede ser idéntico al anterior: compara `retrieved_at`.

## 2. Clasificar las fuentes (tabla "Fuentes" de `META.md`)
| Tipo | Aporta | Límite |
|---|---|---|
| Top cut | Qué gana (posición, especies) | A menudo solo especies: no hay sets |
| Torneo (destacados) | Sets con objeto, habilidad, naturaleza, movimientos | Muestra pequeña, sin repartos |
| Réplica (Victory Road) | Objeto, habilidad, naturaleza, movimientos | Sin repartos de Stat Points |
| Paste (VGCPastes) | Repartos reales | **No son resultados**; hay equipos replicados |

Uso, transformaciones y pares/tríos se calculan solo sobre **resultados** (top cut, torneo, réplica). Los pastes
solo alimentan el set dominante. Nunca uses fuentes de otra regulación: el script las omite y lo avisa.

## 3. Validación
Revisa "Validación con el motor". Si más de la mitad de los equipos tiene errores (el script lo avisa),
**sospecha primero del catálogo del motor** (movepool, habilidades, alias de especies), no de los equipos.
Errores sueltos típicos de la fuente: repartos que no suman el total, texto pegado en la habilidad.
Especies no reconocidas → proponer alias en `data/battle_mechanics/species_aliases.json`.

## 4. Análisis
1. Uso por especie y por transformación en resultados (con su n; marca `(n<10)` en sets dominantes).
2. Pares y tríos: lift > 1 indica núcleos que van juntos más de lo esperable; cita equipos y lift.
3. Set dominante por especie: objeto, habilidad, naturaleza, movimientos y reparto (indica cuántos sets tenían reparto).
4. Contraste con el ladder: delta negativo = especie que el meta usa más que tus rivales (prepárate para verla
   al subir); delta positivo = propia de tu franja de ladder.
5. Amenazas nuevas: "Especies nuevas respecto al META.json anterior" + especies con uso alto en resultados
   que tu equipo no cubre (confírmalo con `vgc-calc`, no de memoria).

## 5. Salida
Resume en español en la sección "Meta" del `findings_doc` (vía `vgc-replays`) o, si se usa sola, responde con:
fuentes y fechas → uso principal → núcleos con lift → amenazas nuevas → qué comprobar con cálculos.
