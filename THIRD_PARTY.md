# Third-party data and notices

The MIT license in `LICENSE` covers this project's own code and documentation. It does not cover the data and
trademarks below.

This is an unofficial fan project. It is not affiliated with, endorsed or sponsored by Nintendo, The Pokémon Company,
Creatures Inc. or GAME FREAK. Pokémon and all related names are trademarks of their respective owners.

## Data sources

| Source | Used for | Files |
| --- | --- | --- |
| [Pokémon Showdown](https://github.com/smogon/pokemon-showdown) (MIT) | Move, Ability and weight metadata with its descriptions; Champions overlay | `data/battle_mechanics/pokemon_showdown.json`, `champions_overlay.json` |
| [damage-calc](https://github.com/smogon/damage-calc) (MIT) | Reference rolls for the differential test | `tests/fixtures/damage_calc_rolls.json` |
| [Serebii](https://www.serebii.net/) | Movesets, M-D roster | `data/catalogs/*/*-movesets.md`, `data/catalogs/reg_m_d/` |
| [GameWith](https://gamewith.ai/pokemon-champions/en/) | Item lists and regulation changes | `data/catalogs/*/item-list.md`, `data/catalogs/reg_m_c/`, `data/catalogs/reg_m_d/` |
| [Game8](https://game8.co/games/Pokemon-Champions) | M-B roster | `data/catalogs/reg_m_b/` |

The catalogs keep game facts only (names, types, base stats, power, accuracy, PP, availability). The sites' own
descriptions were removed. The test fixtures in `tests/fixtures/meta/` keep team compositions from public sources
(VGCPastes, Victory Road, MetaVGC, Cut Explorer) with player names, titles and links replaced.

If you own any of this material and want it changed or removed, open an issue.

The scrapers contact these sites only when you run them. Check each site's terms first and keep the default delays.

## Pokémon Showdown

```
The MIT License (MIT)

Copyright (c) 2011-2026 Guangcong Luo and other contributors http://pokemonshowdown.com/

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

```

## damage-calc

```
The MIT License (MIT)

Copyright (c) 2013-2025 Honko and other contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

```
