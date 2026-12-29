# Replays públicos de Pokémon Showdown

El sincronizador usa la [API de replays documentada por Pokémon Showdown](https://github.com/smogon/pokemon-showdown-client/blob/master/WEB-API.md). Consulta `search.json?format=...` y descarga la representación JSON de cada ID público. Los formatos y el destino se declaran en `data/meta_sources/showdown_replays.json`; otra regulación se añade allí sin cambiar la lógica.

```bash
python tools/scrape_showdown_replays.py REG_M_C
python tools/scrape_showdown_replays.py REG_M_C --dry-run
python tools/scrape_showdown_replays.py REG_M_C --full
python tools/scrape_showdown_replays.py REG_M_C --max-pages 1 --delay 2
python tools/scrape_showdown_replays.py REG_M_C --max-pages 1 --max-replays 1
```

La ejecución normal inicia con la página más reciente de cada formato. Después consulta páginas nuevas hasta el último punto sincronizado. `--full` recorre el histórico accesible mediante el cursor `before=<uploadtime>` y recupera archivos faltantes. `--max-pages` limita las páginas consultadas por formato. `--max-replays` limita las entradas recientes examinadas por formato, útil para una prueba controlada. Si un límite corta un recorrido pendiente, el punto sincronizado no avanza. `--dry-run` consulta las páginas y muestra los faltantes sin descargar replays ni escribir estado.

Los JSON originales se guardan en `reg-m-c/replays/json/<replay-id>.json`. El archivo `sync-state.json` registra IDs descubiertos y el punto sincronizado; cada ejecución comprueba también el archivo real y reintenta los que faltan o estén corruptos. La página se registra antes de iniciar sus descargas, para recuperar una ejecución interrumpida. Los replays existentes válidos no se sobrescriben. El flujo anterior de HTML y `.log` permanece en `reg-m-c/replays/`.

Todas las peticiones son secuenciales, con al menos un segundo entre ellas y un timeout explícito. Los HTTP 429 respetan `Retry-After`; los 429, 5xx y fallos temporales tienen hasta tres intentos con espera creciente. La documentación de la API no publica una cuota numérica de solicitudes. El comando se ejecuta bajo demanda.

La API solo expone replays públicos guardados en Pokémon Showdown. No representa todas las partidas jugadas. Un replay publicado después con un `uploadtime` anterior al último punto sincronizado se recupera con `--full`.
