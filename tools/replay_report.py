#!/usr/bin/env python3
"""Analizador de replays de Pokemon Showdown para Pokemon Champions VGC.

Escanea una carpeta de replays .html descargados de Showdown, extrae el log de
batalla, y produce un reporte agregado en Markdown: record, curva de Elo,
rendimiento por Pokemon, efectividad real de cada movimiento, meta que estas
enfrentando, guerra de clima, leads, y desglose turno a turno de las derrotas.

Uso:
    python3 tools/replay_report.py
    python3 tools/replay_report.py --player USUARIO --dir reg-m-d/replays
    python3 tools/replay_report.py --dir reg-m-d/replays --out reg-m-d/replays/REPORTE.md --tz -5

Los .log extraidos se cachean junto a cada .html y se reutilizan.
"""
from __future__ import annotations
import argparse, collections, datetime, glob, html, os, re, sys
from pathlib import Path

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vgc_engine.replay_state import BattleState

LOGRE = re.compile(r'<script type="text/plain" class="battle-log-data">(.*?)</script>', re.S)


# --------------------------------------------------------------------------- IO
_MEGA_SUFFIX = re.compile(r"-Mega(?:-[XYZ])?$")


def _species(raw: str) -> str:
    """Base species: fusiona las formas Mega con su forma normal.

    Showdown emite `|switch|` con el nombre base y luego `|detailschange|` con la
    forma Mega. Sin fusionarlas, un mismo Pokemon aparece como dos filas y sus
    KOs se atribuyen a la forma equivocada. No toca formas regionales o de genero
    (Indeedee-F, Lycanroc-Dusk, Goodra-Hisui), que si son Pokemon distintos.
    """
    return _MEGA_SUFFIX.sub("", raw.split(",")[0].strip())


def extract(path: str, force: bool = False) -> str | None:
    """Devuelve el log de batalla de un replay .html, cacheandolo como .log."""
    cache = path[:-5] + ".log"
    if os.path.exists(cache) and not force and os.path.getmtime(cache) >= os.path.getmtime(path):
        return open(cache, encoding="utf-8").read()
    raw = open(path, encoding="utf-8", errors="replace").read()
    m = LOGRE.search(raw)
    if not m:
        return None
    log = html.unescape(m.group(1)).replace("\\/", "/")
    open(cache, "w", encoding="utf-8", newline="\n").write(log)
    return log


# ---------------------------------------------------------------------- PARSING
class Battle:
    def __init__(self, path: str, log: str, me: str):
        self.path, self.file = path, os.path.basename(path)
        self.raw = log
        self.lines = [l.split("|") for l in log.splitlines() if l.startswith("|")]
        self.ok = False
        players = {}
        for p in self.lines:
            if p[1] == "player" and len(p) > 3 and p[3]:
                players[p[2]] = (p[3], int(p[5]) if len(p) > 5 and p[5].isdigit() else None)
        self.side = next((k for k, v in players.items() if v[0].lower() == me.lower()), None)
        if not self.side:
            return
        self.foe_side = "p2" if self.side == "p1" else "p1"
        self.elo = players[self.side][1]
        self.opp, self.opp_elo = players.get(self.foe_side, ("?", None))
        ts = re.search(r"\|t:\|(\d+)", log)
        self.ts = int(ts.group(1)) if ts else 0
        win = re.search(r"\|win\|(.+)", log)
        self.win = bool(win) and win.group(1).strip().lower() == me.lower()
        self.forfeit = "forfeited" in log
        self.turns = sum(1 for p in self.lines if p[1] == "turn")
        d = re.search(
            rf"\|raw\|{re.escape(me)}'s rating: \d+ (?:&rarr;|→) <strong>(\d+)",
            log,
            flags=re.IGNORECASE,
        )
        self.elo_after = int(d.group(1)) if d else None
        self.team = [p[3].split(",")[0] for p in self.lines if p[1] == "poke" and p[2] == self.side]
        self.opp_team = [p[3].split(",")[0] for p in self.lines if p[1] == "poke" and p[2] == self.foe_side]
        self.state = BattleState.from_log(log)
        self._walk()
        self.ok = True

    def _walk(self):
        # OJO: el log de Showdown NO registra los 4 seleccionados en preview, solo
        # quien entra al campo. "entered" = pisó el campo, no = fue traído.
        self.brought, self.opp_brought = [], []
        self.leads, self.opp_leads = [], []
        self.kos = collections.Counter()          # mio -> KOs conseguidos
        self.faints = collections.Counter()       # mio -> veces que cayo
        self.moves = collections.defaultdict(collections.Counter)   # mon -> movimiento
        self.hits = []                            # (mon, move, target, efectividad)
        self.weather = []
        self.nick = {}                            # "p1a: Apodo" -> especie real
        started = False
        last_attacker = None
        pending = None
        for p in self.lines:
            k = p[1]
            if k == "turn":
                started = True
            if k in ("switch", "drag") and len(p) > 3:
                slot, species = p[2], _species(p[3])
                self.nick[slot] = species
                mine = slot.startswith(self.side)
                bag = self.brought if mine else self.opp_brought
                if species not in bag:
                    bag.append(species)
                if not started:
                    (self.leads if mine else self.opp_leads).append(species)
            elif k == "detailschange" and len(p) > 3:
                self.nick[p[2]] = _species(p[3])
            elif k == "move" and len(p) > 3:
                mon = self.nick.get(p[2], p[2].split(": ")[-1])
                if p[2].startswith(self.side):
                    self.moves[mon][p[3]] += 1
                    last_attacker = mon
                    pending = [mon, p[3], self.nick.get(p[4], p[4].split(": ")[-1]) if len(p) > 4 else "", "neutro"]
                else:
                    pending = None
            elif k in ("-supereffective", "-resisted", "-immune", "-crit", "-miss", "-fail") and pending:
                pending[3] = {"-supereffective": "super", "-resisted": "resistido",
                              "-immune": "inmune", "-crit": "critico",
                              "-miss": "falla", "-fail": "falla"}[k]
            elif k == "-activate" and pending and len(p) > 3 and "Protect" in p[3]:
                pending[3] = "bloqueado"
            elif k == "faint" and len(p) > 2:
                mon = self.nick.get(p[2], p[2].split(": ")[-1])
                if p[2].startswith(self.side):
                    self.faints[mon] += 1
                elif last_attacker:
                    self.kos[last_attacker] += 1
            elif k == "-weather" and len(p) > 2 and p[2] != "none" and "[upkeep]" not in "".join(p[3:]):
                if not self.weather or self.weather[-1] != p[2]:
                    self.weather.append(p[2])
            if k in ("turn", "upkeep") and pending:
                self.hits.append(tuple(pending)); pending = None
        if pending:
            self.hits.append(tuple(pending))


# ---------------------------------------------------------------------- REPORTE
def bar(n, total, width=18):
    if not total:
        return ""
    f = int(round(width * n / total))
    return "█" * f + "·" * (width - f)


def _public_hp(condition: str) -> str:
    """Remove Showdown's legacy HP color suffix from a public condition."""
    hp = condition.split()[0]
    return re.sub(r"(?<=\d)[gry]$", "", hp)


def _condition_name(condition: str) -> str:
    return condition.removeprefix("move: ")


def _field_summary(
    weather: str | None,
    terrain: str | None,
    field_conditions: tuple[str, ...],
    side_conditions: tuple[tuple[str, tuple[str, ...]], ...],
    my_side: str,
    foe_side: str,
) -> str:
    parts = []
    if weather:
        parts.append(f"clima={weather}")
    if terrain:
        parts.append(f"terreno={terrain}")
    if field_conditions:
        parts.append("campo=" + ",".join(_condition_name(value) for value in field_conditions))
    for side, conditions in side_conditions:
        label = "tu" if side == my_side else "rival" if side == foe_side else side
        parts.append(f"{label}=" + ",".join(_condition_name(value) for value in conditions))
    return " · ".join(parts) or "sin clima/terreno/condiciones"


def report(bs: list[Battle], me: str, tz: int) -> str:
    bs = sorted(bs, key=lambda b: b.ts)
    W = sum(b.win for b in bs); L = len(bs) - W
    o = []
    A = o.append
    A(f"# Reporte de replays — {me}\n")
    A(f"Generado {datetime.datetime.now():%Y-%m-%d %H:%M} · {len(bs)} partidas · "
      f"**{W}-{L}** ({100*W//len(bs) if bs else 0} % victorias)\n")

    A("\n## Cronologia\n")
    A("| Fecha | Elo | Rival | Elo riv. | Turnos | Bajas | Resultado |")
    A("|---|---:|---|---:|---:|:---:|---|")
    for b in bs:
        d = datetime.datetime.fromtimestamp(b.ts, datetime.timezone.utc) + datetime.timedelta(hours=tz)
        A(f"| {d:%d-%b %H:%M} | {b.elo or '—'} | {b.opp} | {b.opp_elo or '—'} | {b.turns} | "
          f"{sum(b.faints.values())}-{sum(b.kos.values())} | "
          f"{'✅ victoria' if b.win else '❌ **DERROTA**' + (' (forfeit)' if b.forfeit else '')} |")
    elos = [b.elo for b in bs if b.elo]
    if len(elos) > 1:
        final_elo = bs[-1].elo_after or elos[-1]
        observed_elos = elos + [b.elo_after for b in bs if b.elo_after]
        A(f"\nElo: {elos[0]} → {final_elo} (**{final_elo-elos[0]:+d}**) · "
          f"pico {max(observed_elos)} · valle {min(observed_elos)}")
        gaps = sum(1 for a, c in zip(bs, bs[1:]) if a.elo and c.elo and a.elo_after and c.elo != a.elo_after)
        if gaps:
            A(f"\n> ⚠️ {gaps} salto(s) de Elo entre replays: hay partidas **no guardadas**. "
              f"La muestra esta sesgada.")

    A("\n## Rendimiento por Pokemon\n")
    A("> Showdown no registra los 4 seleccionados en preview, solo quien **entra al campo**.")
    A("> Un Pokemon con pocas entradas puede haber estado en el bring de todas las partidas")
    A("> sin llegar a jugar — tipico del 4.o slot en victorias rapidas.\n")
    A("| Pokemon | Entro al campo | % | KOs | Cayo | Victorias con el en campo |")
    A("|---|---:|---|---:|---:|---:|")
    rows = collections.defaultdict(lambda: [0, 0, 0, 0])   # traido, kos, faints, wins
    for b in bs:
        for mon in b.brought:
            rows[mon][0] += 1; rows[mon][3] += b.win
        for mon, n in b.kos.items(): rows[mon][1] += n
        for mon, n in b.faints.items(): rows[mon][2] += n
    for mon, (br, ko, fn, wn) in sorted(rows.items(), key=lambda x: -x[1][0]):
        A(f"| {mon} | {br}/{len(bs)} | {bar(br,len(bs))} | {ko} | {fn} | "
          f"{wn}/{br} ({100*wn//br if br else 0} %) |")
    tot = sum(v[1] for v in rows.values())
    if tot:
        top = max(rows.items(), key=lambda x: x[1][1])
        A(f"\nKOs totales: {tot}. **{top[0]} concentra {top[1][1]} ({100*top[1][1]//tot} %).**")

    A("\n## Efectividad real de tus movimientos\n")
    A("| Pokemon | Movimiento | Usos | Super | Neutro | Resistido | Inmune | Bloqueado |")
    A("|---|---|---:|---:|---:|---:|---:|---:|")
    eff = collections.defaultdict(collections.Counter)
    for b in bs:
        for mon, mv, tgt, e in b.hits:
            eff[(mon, mv)][e] += 1
    for (mon, mv), c in sorted(eff.items(), key=lambda x: -sum(x[1].values())):
        n = sum(c.values())
        if n < 2: continue
        flag = ""
        if c["resistido"] + c["inmune"] >= n * 0.4: flag = " ⚠️"
        A(f"| {mon} | {mv}{flag} | {n} | {c['super']} | {c['neutro']+c['critico']} | "
          f"{c['resistido']} | {c['inmune']} | {c['bloqueado']} |")
    A("\n⚠️ = resistido o inmune en ≥40 % de los usos.")

    A("\n## Meta que estas enfrentando\n")
    seen = collections.Counter(); br = collections.Counter()
    for b in bs:
        seen.update(set(b.opp_team)); br.update(set(b.opp_brought))
    A("| Rival | En preview | Entro al campo | Tasa de entrada |")
    A("|---|---:|---:|---:|")
    for mon, n in seen.most_common(20):
        A(f"| {mon} | {n}/{len(bs)} | {br[mon]} | {100*br[mon]//n if n else 0} % |")

    A("\n## Guerra de clima\n")
    A("| Partida | Secuencia | Resultado |")
    A("|---|---|---|")
    dis = 0
    for b in bs:
        d = datetime.datetime.fromtimestamp(b.ts, datetime.timezone.utc) + datetime.timedelta(hours=tz)
        contested = len(set(b.weather)) > 1
        dis += contested
        A(f"| {d:%d-%b} vs {b.opp} | {' → '.join(b.weather) or '—'}"
          f"{' **(disputado)**' if contested else ''} | {'✅' if b.win else '❌'} |")
    A(f"\nClima disputado en **{dis}/{len(bs)}** partidas.")

    A("\n## Leads\n")
    lead = collections.Counter(); leadw = collections.Counter()
    for b in bs:
        key = " + ".join(sorted(b.leads))
        lead[key] += 1; leadw[key] += b.win
    A("| Lead | Veces | Victorias |")
    A("|---|---:|---:|")
    for k, n in lead.most_common():
        A(f"| {k} | {n} | {leadw[k]}/{n} |")

    losses = [b for b in bs if not b.win]
    if losses:
        A("\n## Derrotas — desglose turno a turno\n")
        for b in losses:
            d = datetime.datetime.fromtimestamp(b.ts, datetime.timezone.utc) + datetime.timedelta(hours=tz)
            A(f"\n### {d:%d-%b} vs {b.opp} ({b.opp_elo}) — {b.turns} turnos"
              f"{' · forfeit' if b.forfeit else ''}\n")
            A(f"Rival en preview: {', '.join(b.opp_team)}")
            A(f"\nEntran al campo: **{', '.join(b.brought)}**")
            no = [m for m in b.team if m not in b.brought]
            if no: A(f"\nNo pisaron el campo (banco o 4.o sin usar): {', '.join(no)}")
            A("\n```")
            for p in b.lines:
                k = p[1]
                if k == "turn": A(f"T{p[2]}")
                elif k == "move" and len(p) > 3:
                    who = "TU " if p[2].startswith(b.side) else "RIV"
                    A(f"  {who} {b.nick.get(p[2], p[2])} > {p[3]}"
                      + (f" -> {p[4].split(': ')[-1]}" if len(p) > 4 and ": " in p[4] else ""))
                elif k == "-damage" and len(p) > 3:
                    A(f"        {p[2].split(': ')[-1]} = {_public_hp(p[3])}")
                elif k == "faint": A(f"    XX CAE {p[2].split(': ')[-1]}")
                elif k in ("-boost", "-unboost") and len(p) > 4:
                    A(f"        {'+' if k=='-boost' else '-'}{p[4]} {p[3]} {p[2].split(': ')[-1]}")
                elif k == "-weather" and len(p) > 2 and p[2] != "none" and "upkeep" not in "".join(p[3:]):
                    A(f"    >> CLIMA {p[2]}")
                elif k == "-status" and len(p) > 3: A(f"        estado {p[2].split(': ')[-1]} {p[3]}")
            A("```")
            if b.state.decision_points:
                A("\nEstado observado antes de cada accion (sin inferir informacion oculta):\n")
                A("```")
                for decision in b.state.decision_points:
                    field = _field_summary(
                        decision.weather,
                        decision.terrain,
                        decision.field_conditions,
                        decision.side_conditions,
                        b.side,
                        b.foe_side,
                    )
                    target = f" -> {decision.target}" if decision.target else ""
                    A(f"T{decision.turn} {decision.actor} usa {decision.move}{target} · {field}")
                    A("    " + " | ".join(decision.active))
                A("```")
            final_side_conditions = tuple(
                (side, tuple(sorted(conditions)))
                for side, conditions in sorted(b.state.side_conditions.items())
                if conditions
            )
            final_field = _field_summary(
                b.state.weather,
                b.state.terrain,
                tuple(sorted(b.state.field_conditions)),
                final_side_conditions,
                b.side,
                b.foe_side,
            )
            A(f"\nEstado final observado: {final_field}")
            if b.state.final_active_summary():
                A("\nActivos finales: " + " | ".join(b.state.final_active_summary()))
    return "\n".join(o) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True, help="carpeta con los replays .html")
    ap.add_argument("--player", default=os.environ.get("VGC_PLAYER"), help="usuario de Showdown (por defecto, VGC_PLAYER)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tz", type=int, default=-5, help="offset horario (UTC-5 = -5)")
    ap.add_argument("--force", action="store_true", help="re-extraer logs cacheados")
    a = ap.parse_args()
    if not a.player:
        ap.error("indica --player o la variable de entorno VGC_PLAYER")
    files = sorted(glob.glob(os.path.join(a.dir, "*.html")))
    if not files:
        sys.exit(f"Sin replays .html en {a.dir}")
    bs, bad = [], []
    for f in files:
        log = extract(f, a.force)
        if not log:
            bad.append((os.path.basename(f), "sin battle-log-data")); continue
        b = Battle(f, log, a.player)
        (bs if b.ok else bad).append(b if b.ok else (os.path.basename(f), f"'{a.player}' no aparece"))
    if not bs:
        sys.exit("Ningun replay parseado.")
    txt = report(bs, a.player, a.tz)
    if bad:
        txt += "\n## Archivos omitidos\n\n" + "\n".join(f"- `{n}` — {r}" for n, r in bad) + "\n"
    out = a.out or os.path.join(a.dir, "REPORTE.md")
    open(out, "w", encoding="utf-8", newline="\n").write(txt)
    print(f"{len(bs)} replays procesados"
          + (f", {len(bad)} omitidos" if bad else "")
          + f"\nReporte -> {os.path.normpath(out)}")


if __name__ == "__main__":
    main()
