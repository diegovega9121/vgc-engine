# Reglas de interpretación

Valen para cualquier regulación. Las usan `vgc-replays` y `vgc-meta`.

## Tamaño de muestra
- `(n<3)` en una fila: no construir nada sobre ella. Solo se menciona como dato.
- `(n<10)`: no juzgar esa transformación o composición; como mucho, "tendencia a vigilar".
- No degradar ni eliminar una regla establecida a partir de subgrupos con n<30.
- Recomendar una línea principal solo con n≥15.

## Qué mide cada tabla
- Showdown **no registra los elegidos en preview**, solo quién entra al campo. "No entró" ≠ "no fue llevado".
  El 4.º elegido puede no entrar nunca en victorias rápidas.
- No cortar piezas de utilidad (redirección, pantallas, clima, Fake Out) por métricas ofensivas bajas.
- La fila de transformación **"ninguna"** está sesgada hacia victorias rápidas (se gana antes de necesitar
  transformarse); no indica que convenga no transformarse.
- Un forfeit temprano cuenta como derrota, pero no dice nada sobre el final de la partida: revisa `turns` y `forfeited_by`.
- Los saltos de Elo significan partidas no guardadas: la muestra está sesgada; dilo.

## Fuentes
- **No usar frecuencias de otra regulación** ni mezclar ladder con torneo.
- No clasificar un arquetipo por encaje teórico si hay récord real.
- No descartar una pieza por su ausencia en torneo si tiene récord propio.

## Forma de reportar
- Separar **hecho verificado** (sale de `STATS.json` o del motor), **interpretación** (lectura razonada) e
  **hipótesis** (sin datos aún).
- Un equipo con 0 partidas es una hipótesis de cálculo, no un resultado.
- Todo número va con su n.
