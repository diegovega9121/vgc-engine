# Criterios de interpretación

- **Resuelta:** al menos un miembro tiene ≥50 % de KO en el escenario declarado y actúa antes o sobrevive al golpe rival; también vale una eliminación conjunta demostrada por dos miembros en el mismo turno. La cifra debe salir del JSON.
- **Parcial:** hay un 2HKO reproducido y la pieza atacante puede permanecer para el segundo golpe. Indica supuestos sobre Protect, redirección y daño de área.
- **Sin respuesta:** no se cumple ninguno de los dos criterios anteriores con los escenarios disponibles. «Sin cálculo» es desconocido, no resuelto.
- **Desventaja clara de la Mega principal:** la amenaza la elimina antes de actuar y la Mega no deja KO. La Mega secundaria se justifica solo con cálculos sobre el conjunto de esas amenazas; dos piedras legales permiten una sola Mega Evolución por combate.
- **Repartos:** muestra umbrales que cambian una decisión: actuar antes, sobrevivir un golpe o asegurar OHKO/2HKO. Recomienda una alternativa solo si gana umbrales contra amenazas de frecuencia ≥10 % sin perder otro umbral de frecuencia mayor. El buscador explora candidatos; sus tres primeros no constituyen prueba de optimalidad global.
- **Muestra:** n<3 es dato aislado; 3≤n<10 indica tendencia; n≥10 permite comparación prudente. Una composición solo es línea principal con n≥15.

Ejemplo REG_M_C: Mega Garchomp Z puede cubrir un Gholdengo que presiona a Mega Gardevoir, pero «cubre» exige documentar Earth Power, velocidad, reparto rival asumido y la posibilidad de Helping Hand. Si el KO es solo posible, la decisión depende del rango y no se presenta como seguro.

