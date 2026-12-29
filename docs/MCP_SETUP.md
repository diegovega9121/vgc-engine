# vgc-engine MCP

Expone `vgc_engine` por MCP (stdio) para que una sesión de Claude sin acceso a la red
—o sin shell— pueda consultar los catálogos y **refrescarlos desde sus fuentes**.

## Por qué

El contenedor en la nube no alcanza serebii.net ni gamewith.ai (403 del proxy). Esta
máquina sí. El servidor corre aquí, así que el scraping se dispara desde la conversación
y se ejecuta donde hay red y donde viven los catálogos.

## Instalación

```powershell
pip install -r requirements.txt
python tools\mcp_server.py          # Ctrl+C: si no imprime error, arranca bien
```

Añadir a `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "vgc-engine": {
      "command": "python",
      "args": ["<ruta-al-repo>/tools/mcp_server.py"]
    }
  }
}
```

Reiniciar Claude Desktop. Si `python` no está en PATH, usar la ruta absoluta del
intérprete.

## Herramientas

| Herramienta | Qué hace | readOnly |
| --- | --- | :---: |
| `vgc_list_regulations` | Regulaciones declaradas, conteos y qué catálogos existen en disco | ✓ |
| `vgc_get_pokemon` | Tipos, bases, habilidades, debilidades/resistencias/inmunidades, stats finales con SP y naturaleza | ✓ |
| `vgc_type_effectiveness` | Multiplicador de un tipo contra una especie o Mega; acepta habilidad conocida para Levitate | ✓ |
| `vgc_get_movepool` | Movepool legal con filtros por tipo, categoría, potencia mínima y substring | ✓ |
| `vgc_search_pokemon` | Filtra el roster por tipo, habilidad, movimiento conocido, umbrales de stats base y `name_contains` (subcadena sin distinguir mayúsculas) | ✓ |
| `vgc_calculate_damage` | Cálculo de daño con trazas, multiimpacto, bayas y carga (`charge_state`, `field_abilities`); los 16 `rolls`, `ko_probability_exact` (crítico aleatorio y precisión incluidos), `critical_chance`, bloque `analysis` y, con `distribution: true`, `hp_after` | ✓ |
| `vgc_speed_tiers` | Ranking de Velocidad, de builds explícitas o del roster al benchmark | ✓ |
| `vgc_turn_order` | Orden de turno de 2 a 4 activos (`pokemon`, con lado, movimiento y Unburden) por prioridad y Velocidad efectiva, con empates marcados; `attacker`/`defender` sigue valiendo para dos | ✓ |
| `vgc_bring4` | Bring 6 / Pick 4: para cada selección de `select_count`, cuántos miembros distintos OHKOan/2HKOan cada amenaza, amenazas sin respuesta, velocidad, debilidades compartidas, conflicto de Megas, modos (Tailwind, Trick Room, clima, terreno, Intimidate, Fake Out, redirección), frontera de Pareto y, con `include_leads`, los pares de lead. Hechos, sin puntuación | ✓ |
| `vgc_spread_benchmark` | Con `stat` calcula el mínimo en un stat con rolls fijos. Con `stats` (1–3) y `constraints` optimiza supervivencia, KO y Velocidad. Devuelve `best` y un frente de Pareto global sobre las naturalezas evaluadas | ✓ |
| `vgc_turn_outcomes` | Distribución de uno o dos turnos con empates, bloqueo de prioridad, precisión, críticos, estados admitidos, bayas y cambio de objetivo tras un KO. Los PS se miden después de las acciones y antes de los efectos finales del turno. Si una transición necesaria queda sin soporte, devuelve solo `analysis` con `UNSUPPORTED` y los motivos en `analysis.unsupported` | ✓ |
| `vgc_validate_team` | Species/Item Clause, bans, Megas, habilidades, movimientos y presupuesto de Stat Points | ✓ |
| `vgc_reconcile_hit` | Clasifica un golpe declarado y devuelve los repartos rivales compatibles. `roll_member` comprueba si un daño exacto coincide con una tirada para el set conocido o algún candidato del modelo. [Conciliación de daño](DAMAGE_AUDIT.md#4-clasificación) | ✓ |
| `vgc_damage_audit` | Resume `DAMAGE_AUDIT.json` (ya generado) por especie o partida, con el recuento `roll_member`; no lo regenera | ✓ |
| `vgc_session_start` / `vgc_session_snapshot` | Crea (con clima, terreno, `trick_room`, `tailwind_sides`) o consulta una sesión de batalla en memoria | ✗ / ✓ |
| `vgc_session_switch` / `vgc_session_advance_turn` / `vgc_session_close` | Modifica, avanza o descarta una sesión en memoria | ✗ |
| `vgc_session_resolve_actions` | Resuelve ataques, carga de dos turnos, Protect, Parting Shot con `pivot_reserve_index` y autodebilitamiento de Misty Explosion | ✗ |
| `vgc_scrape` | `validate` \| `catalog` \| `movesets` — refresca los catálogos de regulación | ✗ |
| `vgc_refresh_battle_mechanics` | Refresca el catálogo global de mecánicas (habilidades/movimientos) desde Showdown | ✗ |

`vgc_scrape` y `vgc_refresh_battle_mechanics` son las únicas con `openWorldHint: true`
(ambas invocan scrapers de red); las herramientas de sesión solo modifican estado
efímero en memoria.

`vgc_type_effectiveness` recibe `regulation_id`, `move_type`, `species` y `ability`
opcional. Responde JSON con `move_type`, `species` canónica, `ability` y
`effectiveness`. Por ejemplo, Tierra contra Mega Garchomp Z con Levitate devuelve
`0.0`. La herramienta no altera una sesión.

`attacker_tera_type`/`defender_tera_type` (daño) y `tera_type` (validación de equipo) devuelven
error mientras la regulación no declare `allow_tera: true`; Champions no tiene Teracristalización
por ahora y ninguna regulación la declara. `vgc_validate_team` aplica siempre 66 Stat Points en total y
32 por stat: no son parámetros, y un reparto que los excede sale como `legal: false` con su motivo.
También devuelve `checks_skipped` cuando una comprobación no se pudo hacer (p. ej. regulación sin lista
blanca de objetos): ausencia de error no equivale a comprobación superada.

**Errores.** Toda herramienta devuelve los errores como JSON
`{"error": {"code": ..., "message": ..., "candidates": [...]}}`. Códigos: `pokemon_not_found`,
`pokemon_banned`, `move_not_in_movepool`, `move_banned`, `item_not_found`, `item_banned`,
`ability_not_available`, `regulation_not_found`, `mechanic_not_allowed` (p. ej. Tera),
`unsupported_mechanic`, `state_required`, `invalid_input` e `internal_error`. `candidates` trae
nombres cercanos cuando hay un error tipográfico.

**Campos heredados.** En `vgc_calculate_damage`, `rain`, `sun`, `screen`, `attack_boost` y `defense_boost`
siguen funcionando pero están deprecados: usar `weather` y las etapas por stat (`attacker_atk_stage`,
`defender_def_stage`…). Combinar `attack_boost` con una etapa ofensiva, o `defense_boost` con una
defensiva, devuelve error para no contar la misma etapa dos veces. La respuesta incluye `limitations`
con los efectos presentes que el motor no aplica.

`vgc_calculate_damage` acepta `weather="primordialsea"`, `field_abilities`,
`defender_ally_abilities` (Friend Guard del aliado del defensor, ×0,75) y
`charge_state="fresh"` (por defecto) o `"charged"`. Los diez ataques de carga
legales en M-B/M-C devuelven `charging: true` y daño cero en el primer turno,
salvo si el clima efectivo o Power Herb omiten la carga (Power Herb es calculable, pero no está en el catálogo de objetos legales de M-B ni de M-C). La respuesta incluye
`charge_boost`, `charge_rules`, `consumed_item`, `self_boost_rules` y
`attacker_stage_changes`. Las sesiones guardan la carga por Pokémon; tras
`vgc_session_advance_turn` liberan el ataque al resolver acciones, incluso si no
se vuelve a declarar (`actions: []` es válido si hay una carga pendiente). Sueño,
congelación y retroceso pausan la liberación. La sesión también resuelve la
semiinvulnerabilidad de Fly/Bounce, Dig, Dive y Phantom Force, sus ataques
excepcionales, Smack Down y la ruptura de Protect por Phantom Force; el evento
expone `target_charge_rule`, `interrupted_charge` o `broke_protect` cuando aplica.

## Notas de diseño

- **Una capa fina.** El servidor no reimplementa mecánica: delega en `vgc_engine`
  (`BattleEngine`, `rank_speed`, `validate_team`) y en `tools/scrape_regulation.py`.
  Sigue el límite de `ARCHITECTURE.md`: es un adaptador en `tools/`, no dominio.
- **Sin ramas por regulación.** `regulation_id` es un parámetro; un `data/regulations/*.json`
  nuevo queda disponible sin tocar el servidor.
- **Scrapes reanudables.** `max_pages` acota la corrida para no chocar con el timeout del
  cliente; lo ya bajado queda en la caché, así que llamadas sucesivas terminan el trabajo.
  Tras un scrape el motor se recarga solo.
- **Errores accionables.** Un nombre mal escrito devuelve candidatos cercanos
  (`'Lucario Z'` → `Did you mean: Mega Lucario Z?`), y un movimiento fuera del movepool
  remite a `vgc_get_movepool`; un movimiento prohibido se informa explícitamente como
  prohibido. La validación de objetos distingue un objeto inexistente de uno prohibido.

## Verificado

Las consultas de regulación se ejercitaron contra REG_M_B (323 formas) y REG_M_C (358 formas):
búsqueda de Rage Powder devuelve 7, Aura Sphere de Lucario Z sobre Kingambit da
128–151 % ×4 OHKO, el equipo M-C v1 valida legal, y una lista con Leftovers duplicado y
Mirror Coat en Archaludon se rechaza con los dos motivos.

Defectos conocidos: [KNOWN_ISSUES.md](KNOWN_ISSUES.md).

## Sesiones de batalla

El servidor también expone sesiones de combate en memoria: `vgc_session_start`,
`vgc_session_snapshot`, `vgc_session_switch`, `vgc_session_advance_turn`,
`vgc_session_resolve_actions` y `vgc_session_close`. Conserva el `session_id` devuelto por el
inicio para cada llamada siguiente. Las sesiones son locales al proceso MCP, tienen una
capacidad LRU acotada y se pierden si el servidor se reinicia; no son almacenamiento persistente.

`vgc_session_start` acepta clima, terreno, `trick_room` y `tailwind_sides` iniciales; ninguna acción
de sesión puede activar Trick Room ni Tailwind después. Las respuestas de sesión llevan `event_count` y no
el historial completo; las acciones devuelven sus eventos nuevos y `vgc_session_snapshot` acepta
`include_events: true` para recuperar todo.

## Alias `species`

Los Pokémon de `vgc_calculate_damage`, `vgc_speed_tiers`, `vgc_turn_order` y de las herramientas de sesión (`MonSpec`)
aceptan `species` como alias de `name`; `name` sigue siendo el campo canónico y cualquier otro campo extra se rechaza
(`extra_forbidden`).


The damage probability includes random critical hits by default. Set `include_critical: false` to calculate without random critical hits, or `critical: true` to force one. With `distribution: true`, `hp_after` maps HP to reduced rational probabilities. Unsupported calculations report the missing effects in `analysis.unsupported`.

Use `attacker_critical_stage: 2` on a damage request or `critical_stage: 2` on a turn active to represent an already applied Focus Energy.

`vgc_turn_outcomes` accepts an optional `status_turns` counter for a sleeping or frozen active. Omit it for a newly applied status. If a reachable action requires an unsupported effect, inspect `analysis.unsupported`. The response contains only `analysis` in that case. In damage audits, `roll_member` is null when the observed value cannot be compared to a single exact hit, including reports generated by an older engine.
