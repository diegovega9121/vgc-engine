# Regulación sin perfil

Cuando el usuario juega una regulación que no tiene `data/replay_profiles/<ID>.json`:

1. Comprueba que existe `data/regulations/<id>.json`. Si no existe, la regulación no está en el motor:
   dilo y para (primero hay que declararla y generar sus catálogos con `tools/scrape_regulation.py`).
2. Genera un borrador (no escribe nada):
   ```
   python -X utf8 tools/replay_stats.py --propose-profile <ID>
   ```
   Imprime el JSON por stdout y, por stderr, de dónde salió cada valor.
3. Muestra el borrador al usuario, señalando lo inferido (`showdown_format`, `game_type`, `transformation`),
   y **pide confirmación**. Si hay varios formatos en la carpeta, pregunta cuál.
4. Solo con confirmación, guárdalo en `data/replay_profiles/<ID>.json`.
5. Al cambiar de regulación se crea un `findings_doc` nuevo; nunca se mezclan partidas de regulaciones distintas.

Transformaciones soportadas por el script: `mega`, `tera`, `none`. Una mecánica nueva (p. ej. Dynamax) requiere
añadir su evento de Showdown a `TRANSFORMATION_EVENTS` en `tools/replay_stats.py`, con su test.
