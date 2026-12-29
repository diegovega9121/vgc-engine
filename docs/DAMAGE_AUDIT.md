# Conciliación de daño (`damage_audit`)

Contrasta cada golpe directo de los replays del jugador con `BattleEngine.damage()` y deduce los repartos
rivales compatibles. Solo consume el motor: no aplica ningún multiplicador a mano y no toca la fórmula.

| Pieza | Papel |
| --- | --- |
| `vgc_engine/damage_observation.py` | Extrae `HitObservation` de un log (sobre `BattleState`; solo estado observado). |
| `vgc_engine/damage_reconcile.py` | Cálculo con el contexto exacto del golpe, clasificación y deducción de repartos. |
| `tools/damage_audit.py` | Adaptador CLI: perfil, elección del paste propio, agregación, `DAMAGE_AUDIT.json/.md`. |
| MCP `vgc_reconcile_hit` / `vgc_damage_audit` | Solo lectura: un golpe declarado / resumen del JSON ya generado. |

```
python -X utf8 tools/damage_audit.py --regulation REG_M_C [--player <usuario>] [--team "<equipo>.md"]
    [--species "Mega Raichu Y"] [--match <id>] [--rounding any|showdown] [--include-public]
```

Lee `data/replay_profiles/<ID>.json` y escribe `<folder>/replays/DAMAGE_AUDIT.json` y `.md` (determinista salvo
`generated_at`). Solo cuenta las partidas del jugador; `replays/json/` de terceros solo con `--include-public`
(no hay lado propio, así que sus golpes salen `excluded/no_player_side`).

## 1. Extracción (`HitObservation`)

Cada `|move|` abre un bloque que dura hasta el siguiente `|move|`, `|turn|`, `|upkeep|` o cambio de Pokémon.
Los `|-damage|` sin `[from]` del bloque son los golpes de ese movimiento, uno por objetivo (el multigolpe se
fusiona y trae `hit_count`). El daño se mide en la línea `-damage`, así que Sitrus u otra curación posterior
no lo altera.

Campos: turno, atacante y objetivo (posición, especie del motor, lado, Mega/Tera), `hp_before`/`hp_after`
(PS exactos del lado propio; porcentaje sobre 100 en el rival), clima, terreno, pantallas del lado objetivo,
Tailwind, Trick Room, etapas acumuladas **en el `|move|`** (el +1 SpA de un Electro Shot anterior), estados,
`spread`/`targets_at_use` (la reducción de área depende de los objetivos vivos *al usar* el movimiento: uno que se protege cuenta; el `[spread]` del log solo lista los golpeados y se usa de respaldo), `critical`,
`effectiveness`, `hit_count`, `helping_hand` (el aliado lo usó antes), objeto y habilidad conocidos de
ambos (`source`: `revealed_before`, `revealed_in_move`, `revealed_later`, `consumed_before`, `unrevealed`,
`trace`). Un objeto revelado después (Life Orb por su retroceso, Sitrus al final) también cuenta para el golpe:
no se adquiere ni se pierde un objeto sin evento en el log.

`exclusion`: `protect`, `disguise`, `substitute`, `immune`, `no_damage`. `lower_bound_only` (con motivo):
`faint`, `focus_sash`, `sturdy`, `endure` (el daño real es al menos el observado). El daño con `[from]`
(retroceso, Life Orb, clima, Rocky Helmet…) no es un golpe y se cuenta en `ignored_damage`.

Un movimiento de carga (Electro Shot) que se libera en el mismo bloque (lluvia, Power Herb) se calcula `fresh`;
el que se libera el turno siguiente, `charged`.

## 2. Cálculo

`calc_hit` construye el `BattleContext` del golpe (clima, terreno, pantalla según categoría y sin crítico,
etapas de ambos, estados) y llama a `damage()` con `spread`, `targets_alive`, `helping_hand`, `critical`,
`defender_current_hp` (Multiscale: no está a tope si la lectura es < 100) y `charge_state`. Con multigolpe suma
los primeros `hit_count` golpes de `per_hit`. Un crítico ignora las bajadas de ataque del atacante.

Es `engine_gap` (se marca con el mensaje y **no se estima**): el motor lanza un error de regla faltante, el
movimiento tiene potencia 0 sin regla de peso (daño fijo o variable: Super Fang), una carga que seguiría
cargando, una especie o Mega que no está en el roster del catálogo (hoy Mega Meganium y Mega Scrafty).

### Sets propios
Salen del paste: `--team <equipo.md>` o, sin él, el paste de `teams_dir` que mejor encaja con cada partida
(mismas especies que las 6 traídas, movimientos usados contenidos en el paste, el más reciente creado antes de
la partida). `own_set_uncertain` lista las razones: paste con fecha `Creado:` posterior a la partida, especies o
movimientos que no coinciden, objeto revelado distinto del del paste. Con el set propio incierto el golpe se
clasifica igual pero **no entra en la deducción de repartos**. Sin paste, el golpe sale `excluded/own_set_unavailable`.

### Sets rivales
Especie, Mega, habilidad y objeto salen del log. Lo no revelado se enumera: la habilidad entre las de la forma
(una sola si la forma tiene una única), el objeto ofensivo entre Life Orb, Expert Belt, Muscle Band, Wise Glasses y
el potenciador del tipo del movimiento (Choice Band/Specs no existen en el catálogo de la regulación). Un
objeto defensivo no revelado se supone ausente: una baya reductora que actuara habría quedado en el log.
`META.json` (`dominant_sets`) solo aporta la hipótesis nombrada `meta_dominant (asumido)` y ordena las 5
soluciones «más cercanas»; nunca filtra. Si su objeto es una Mega Stone de otra Mega (Raichunite Y vs Mega Raichu X)
no se aplica.

## 3. Redondeo de los porcentajes rivales

Showdown muestra un entero. Cada lectura `p` se convierte en el intervalo de fracciones de PS reales que pueden
mostrarla; el daño observado es `[antes_lo − después_hi, antes_hi − después_lo]`.

| Método | Intervalo de `p` | Uso |
| --- | --- | --- |
| `any` (por defecto) | `[(p−1)/100, (p+1)/100]`; `[0.995, 1]` para 100; 0 exacto si cae | Unión de floor, nearest y ceil: no supone ninguno. |
| `showdown` | `((p−1)/100, p/100]`; 100 solo a tope; 99 si < 100 % | `ceil(100·r)` con 99 bajo el 100 %, verificado en `sim/pokemon.ts` (`getHealth`). |

`any` nunca excluye por error de redondeo pero es la mitad de discriminante: **el golpe del 72 % de Mega
Gardevoir (100→28) no excluye el set defensivo 32/11/23 con `any` (rango 59,9–70,7 %) y sí con `showdown`**
(0,74 pp por encima). Los de 75 % y 69 % lo excluyen con ambos.

Con PS exactos se compara el entero observado con `[low − 1, high + 1]` PS: el tope de **1 PS**
(`EXACT_TOLERANCE_HP`) absorbe que el motor multiplica en coma flotante y Showdown redondea cada modificador
(cadena de 4096). La misma holgura se aplica al rango del motor en el caso rival.

## 4. Clasificación

`within` (dentro), `below`/`above` (fuera, `diff_pp` en puntos del máximo del objetivo: `>0` = lo observado
supera al motor), `lower_bound_only` (el golpe debilitó: el daño real es ≥ lo observado; si el máximo del motor
no llega a ello, `above`), `excluded`, `engine_gap`.

El estado de un golpe contra un rival con set desconocido se mide contra **la unión de todos los repartos
legales** (66 SP, 32 por stat, cualquier naturaleza, todas las habilidades/objetos candidatos): el daño es
monótono en la estadística y en los PS, así que los extremos acotan la unión (método de esquinas; supone
continuidad entre ellos). Además cada `hypotheses[]` clasifica el golpe contra un set concreto. Si el golpe
queda `above` (o todas las hipótesis nombradas quedan `above`) se listan en `possible_causes` las
explicaciones verificables con `would_explain`: crítico no registrado, Helping Hand no registrado, objeto
ofensivo propio distinto del paste (Life Orb, Expert Belt, Muscle Band, Wise Glasses) y `own_set_uncertain`.
No se elige una sin evidencia.

`roll_member` comprueba si el daño observado pertenece a las tiradas del motor. En hipótesis con set conocido
usa ese set. Si el rival es desconocido, busca una tirada compatible entre los candidatos del modelo.
El campo puede ser `null` si el golpe no permite compararlo, por ejemplo por porcentaje, truncamiento al
debilitar o múltiples impactos. La pertenencia complementa `status` y no modifica la clasificación por rango.

## 5. Deducción de repartos rivales

Por especie, rol y partida (cada rival lleva su set) se enumeran las combinaciones legales compatibles con
**todos** los golpes conciliables de ese rival. El presupuesto es ≤ 66 SP (el motor no exige gastar los 66) y
≤ 32 por stat. Como defensor: HP × (Def **o** SpD según la categoría del movimiento, como hace el motor) × naturaleza
(agrupadas por su efecto sobre la estadística) × habilidad. Como atacante: SP ofensivos × naturaleza × objeto × habilidad.

Salida por especie y partida: nº de soluciones, rangos de SP por stat, efectos de naturaleza compatibles,
habilidades y objetos compatibles, **índice de volumen** (`HP × estadística defensiva`, mínimo y máximo), ejemplares
de mínimo/máximo volumen y las 5 soluciones más cercanas a `META.json`. Sin ninguna: `no_legal_solution` con
`conflicting_hits` (los golpes cuya retirada permite una solución) y el `nearest_miss`.

Agregación (`species_summary`): partidas y golpes por especie, rango global del índice de volumen, mediana de
puntos medios, `per_match` y `consistent_across_matches` (¿hay un volumen común a todas las partidas?). Un rango
por partida distinto no prueba que cada rival llevara un reparto distinto: 69–75 % cae dentro de la dispersión
de las 16 tiradas (85–100 %), y los tres golpes de Mega Raichu Y son compatibles con un único volumen.

El coste lo domina la enumeración (~35 mil combinaciones por golpe); el motor se consulta una vez por valor de
estadística y el resto son búsquedas en tablas (se cachea además por especie, rol y valor). La auditoría completa
de REG_M_C tardaba ≈ 50 s con 163 partidas (medido en octubre; el informe del 2026-11-08 cubre 355).

## 6. Límites

- Facade y Hex se calculan con el estado observado. Una potencia variable sin regla, como Brine, puede seguir
  dando un rango de daño base. Una potencia 0 sin regla aplicable, una carga sin resolver u otro error que
  impida el cálculo produce `engine_gap`. Consultar los límites y discrepancias en
  [las mecánicas del motor](BATTLE_MECHANICS.md#expanded-reference-comparison).
- El reconciliador usa los modificadores 4096 por etapas del motor. Friend Guard requiere identificar al aliado
  del defensor, y el contexto extraído del replay solo pasa habilidades de campo.
- Tera: ninguna regulación declara `allow_tera`, así que un golpe con Tera observado sale `engine_gap` con el mensaje del
  motor en vez de calcularse con una mecánica que Champions no tiene.
- Las pantallas usan 2732/4096 en dobles y el crítico las ignora. El contexto incluye las habilidades de campo
  reconstruidas del replay, como Cloud Nine o Air Lock.
- El cálculo de Psyshock usa Def, pero la búsqueda de repartos defensivos aún elige qué stat variar por la
  categoría del movimiento. Los repartos inferidos para movimientos que usan un stat defensivo distinto
  del que corresponde a su categoría requieren validación aparte.
- Un rival no revelado con varias habilidades que cambian el rango se enumera; si no cambian ningún rango se colapsan
  y se reportan todas como compatibles.
- Los porcentajes públicos no distinguen un set de otro cuando los rangos se solapan: el resultado es un conjunto
  de soluciones, no un punto.
- La elección automática del paste usa el contenido de los `.md` de `teams_dir` (hoy varios pastes de septiembre
  no están completos o no existen): esas partidas salen `own_set_unavailable` o `own_set_uncertain`.

## 7. Cambios en módulos existentes

- `replay_state.BattleState`: con logs reales `|-mega|…|Raichu|Raichunite Y` ya no degrada la especie a la base
  (solo adopta la especie del evento si es una forma Mega); `Mimikyu-Busted` resuelve a `Mimikyu`.
- `mechanics.mechanic_id` pasó a estar cacheada (es pura; el motor la llama ~100 veces por cálculo).
