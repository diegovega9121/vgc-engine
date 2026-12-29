---
name: vgc-calc
description: Cálculos de daño, velocidad y orden de turno con el motor del repo para la regulación activa. Úsala siempre que haga falta un número de daño, un KO, un umbral de Stat Points o una comparación de velocidad, tanto al analizar replays como al armar o ajustar equipos. Nunca estimes daño de memoria.
---

# Cálculos con el motor

Todo número de daño o velocidad que se reporte debe salir del motor **en esta sesión**.
Las reglas de juego (fórmula de stats, límites, transformaciones) las define el motor y `data/regulations/`;
esta skill no las repite. Lee también `.claude/skills/vgc-replays/references/correcciones-generales.md`.

## Herramientas (en este orden de preferencia)
1. MCP `vgc_calculate_damage`, `vgc_speed_tiers`, `vgc_turn_order`, `vgc_get_pokemon`, `vgc_get_movepool`
   (servidor `tools/mcp_server.py`), con `regulation_id` del perfil activo.
2. Si el MCP no está disponible: `VGC_REGULATION=<ID>` + `tools/champcalc.py` (`PK`, `MV`, `Mon`, `stat`, `eff`, `dmg`)
   o `BattleEngine.for_regulation(<ID>).damage(...)` desde un script en el scratchpad.

## Reglas
- **Habilidad siempre explícita** en atacante y defensor, aunque parezca obvia.
- Repartos de Stat Points y naturaleza del rival, en este orden: reales (open team sheet, pastes) →
  **deducidos** en `<folder>/replays/DAMAGE_AUDIT.json` cuando existan para esa especie (`species_summary`,
  o MCP `vgc_damage_audit`; cada rival lleva su reparto por partida, usa el rango de volumen y no un punto) →
  `META.json` (`dominant_sets`), que siempre se marca **asumido** en la respuesta y en el documento.
  Para contrastar un golpe observado con un set concreto usa MCP `vgc_reconcile_hit`.
- Usa los parámetros de campo del motor en lugar de multiplicar a mano: `weather`, `terrain`, `targets_alive`
  (movimientos en área), `helping_hand`, `screen`, etapas por stat, `critical`, `defender_current_hp`, estados.
- **Sin Tera**: Champions no tiene Teracristalización por ahora; el motor rechaza `attacker_tera_type`/
  `defender_tera_type` mientras la regulación no declare `allow_tera`. No la supongas en cálculos ni equipos.
- `extra_modifier` solo para un efecto verificado que el motor no modela; nunca para clima, terreno, STAB,
  pantallas, Tera ni objetos/habilidades soportados.
- Lee la traza que devuelve el motor (`applied_damage_rules`, `item_damage_rules`, `defender_ability_rules`,
  `field_damage_rules`, `ability_rules`, habilidades seleccionadas) y cita lo relevante: confirma que se aplicó lo que esperabas.
- Scrappy/Mind's Eye ignoran la inmunidad Fantasma a Normal/Lucha (aparecen en `ability_rules`; `vgc_type_effectiveness` acepta `attacker_ability`). Thermal Exchange no anula el Fuego: sube Atk +1 tras el golpe (`defender_attack_stage_after`); su inmunidad a quemadura no está modelada (sale en `limitations`).
- `create_pokemon(nature=...)` acepta nombre (cualquier mayúscula) o dict; un nombre inválido lanza `InvalidNature` con las 25 válidas.
- Lee `limitations`: si trae algún efecto (Wonder Guard, Protosynthesis, Friend Guard sin lado…), el número está
  incompleto; dilo y no lo compenses con `extra_modifier`.
- Orden de turno: `vgc_turn_order` con `pokemon` (2-4 activos, lado, movimiento, `item_consumed`) aplica prioridad,
  Unburden, Tailwind por lado y Trick Room; los empates salen en `speed_ties`.
- Umbrales de Stat Points (cuánto HP para aguantar X, cuánta Speed para superar Y): `vgc_spread_benchmark`.
- Qué cuatro llevar y con qué lead frente a un equipo concreto: `vgc_bring4` (hechos por selección; la decisión es tuya).
- El motor es sin estado: Tera Shell, Wonder Guard y Protosynthesis no se aproximan. Friend Guard del aliado
  rival va en `defender_ally_abilities` (no en `field_abilities`); Facade/Hex leen `attacker_status`/`defender_status`.

## Si falta una mecánica
**No estimes ni calcules a mano.** Si el motor devuelve un error de regla faltante o no modela el efecto,
repórtalo como límite del motor, deja el número como **pendiente de motor**, regístralo en la sección "Huecos"
del `findings_doc` y redacta para el agente del repositorio una petición con criterio de aceptación y un caso
de prueba, para implementarlo en `data/battle_mechanics/engine_rules.json`.

## Cómo reportar
Rango de daño en % y en PS, probabilidad de KO si aplica, parámetros usados (incluidos los asumidos)
y la regla de la traza que decide el resultado. En español.
