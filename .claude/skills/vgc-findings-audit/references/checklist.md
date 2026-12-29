# Revisión que requiere lectura del modelo

El script detecta patrones concretos; revisa además estos nueve fallos observados el 2026-10-03. Cita el dato o log que justifica cada corrección.

1. **Tipos:** Incineroar y Kingambit fueron contados como resistentes a Hada. Resuelve la forma exacta y consulta `BattleEngine.type_effectiveness()`; revisa también afirmaciones en tablas y frases colectivas.
2. **Muestra antigua:** hubo cortes n=100 cuando `STATS.json` ya tenía 151. Recorre cifras en el texto libre y contrástalas con `totals`, `metrics.all` y los filtros de `matches[]`.
3. **Recomendaciones contradictorias:** v14 y el núcleo Gardevoir aparecían ambos como línea principal. Busca «línea principal», «elegido», «por defecto» y reglas de preview en todas las secciones; deja una recomendación vigente.
4. **Estado de equipo:** v2-A figuraba con «0 partidas» pese a 24. Cruza cada etiqueta de equipo con la composición y su n; distingue propuesta sin partidas de versión ya jugada.
5. **Pendiente resuelto:** arena, Rising Voltage o reacciones a Intimidate permanecían en «Huecos» tras implementarse. Reproduce el caso con el motor y cambia su estado; conserva la corrección de reglas de la regulación.
6. **Mismo cálculo, cifras distintas:** una cifra de daño puede cambiar por reparto, objeto o clima. Busca repeticiones de atacante, movimiento y objetivo; reproduce cada escenario y anota esos parámetros junto al resultado.
7. **Cálculo sin procedencia:** el daño especial a Tyranitar bajo arena se presentó como verificado cuando faltaba el ×1,5 a SpD. Recalcula con el motor actual y marca motor, «a mano» o «asumido» según corresponda; no conviertas una aproximación en resultado definitivo.
8. **Lectura del log:** se atribuyó a Trace el terreno final, pero el Rillaboom rival entró después. Abre el replay citado, sigue el orden de eventos y corrige sujeto y turno.
9. **Set supuesto:** un set rival de `META.json` se citó sin «asumido». Separa movimientos u objetos revelados en logs de sets inferidos o elegidos para calcular.

Para recomendaciones apoyadas en n<10, usa `vgc-replays/references/interpretacion.md`: descríbelas como indicios, no conclusiones.

