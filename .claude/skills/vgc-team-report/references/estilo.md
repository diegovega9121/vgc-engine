# Estilo del informe

Español; conclusión al principio de cada sección; una idea por párrafo. Cada frecuencia lleva fuente, ventana y n. Separa «Hecho verificado», «Interpretación» e «Hipótesis». No afirmes KO sin cálculo del JSON ni uses frecuencias de otra regulación. n<10 siempre lleva su marca.

Notación obligatoria de cada línea de daño:

`- Ofensivo: <puntos y naturaleza> <Pokémon> (<habilidad>, <objeto>) <movimiento> [campo/área/ayuda] vs. <puntos y naturaleza> <rival> (<habilidad>) [condiciones]: <mín>–<máx> PS (<mín>–<máx> %) — <resultado> [asumido: set rival de META.json]`

Usa `- Defensivo:` cuando ataca el rival. Conserva PS y porcentaje precisos del JSON; el validador admite ±1 punto porcentual por redondeo. Declara clima, terreno, área (`targets_alive=2`), Helping Hand y pantallas si afectan. Si el motor no modela una secuencia de turnos, no la presentes como cálculo directo.
Incluye el `n` de cada set dominante citado en «Fuentes y supuestos» o junto al cálculo; ese `n` puede tener una base distinta del total de equipos completos para arquetipos.

Por ejemplo: `- Ofensivo: 32+ SpA Mega Gardevoir (Pixilate, Gardevoirite) Expanding Force [área, Psychic Terrain, Helping Hand] vs. 32 HP / 11 Def Mega Raichu-Y (No Guard): 150–176 PS (129–152 %) — OHKO garantizado [asumido: reparto de VGCPastes]`. El ejemplo enseña formato; **sus cifras no se copian** al informe salvo que aparezcan en el JSON de la ejecución.
