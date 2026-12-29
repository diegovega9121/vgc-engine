"""Regulation-neutral Showdown/website species naming conventions."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import re

from .mechanics import mechanic_id


ALIASES_PATH = Path(__file__).resolve().parents[1] / "data" / "battle_mechanics" / "species_aliases.json"
REGIONS = {"Hisuian": "Hisui", "Alolan": "Alola", "Galarian": "Galar", "Paldean": "Paldea"}


@lru_cache(maxsize=1)
def declared_aliases() -> dict[str, str]:
    data = json.loads(ALIASES_PATH.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("aliases"), dict):
        raise ValueError(f"Invalid species aliases: {ALIASES_PATH}")
    return {mechanic_id(name): canonical for name, canonical in data["aliases"].items()}


def aliases_for(canonical: str) -> set[str]:
    """Generate only structural aliases; ambiguous defaults live in JSON."""
    names = {canonical}
    plain = re.sub(r"\s*\([^)]*\)", "", canonical).strip()
    plain = re.sub(r"^Mega (.+?) Mega$", r"Mega \1", plain)
    names.add(plain)
    if plain.endswith(" Mega"):
        names.add("Mega " + plain.removesuffix(" Mega"))
    for adjective, suffix in REGIONS.items():
        if plain.startswith(adjective + " "):
            names.add(plain.removeprefix(adjective + " ") + "-" + suffix)
    if plain.startswith("Eternal "):
        names.add(plain.removeprefix("Eternal ") + "-Eternal")
    if plain.startswith("Female ") or plain.startswith("Male "):
        sex, base = plain.split(" ", 1)
        names.add(base + "-" + sex[0])
    if canonical.endswith("(Female)") or canonical.endswith("(Male)"):
        sex = "F" if canonical.endswith("(Female)") else "M"
        names.add(plain + "-" + sex)
    if plain.startswith("Mega "):
        base = plain.removeprefix("Mega ")
        names.add(base + "-Mega")
        names.add(base + " Mega")
        special = re.match(r"^(.+?) ([XYZ])$", base)
        if special:
            names.add(f"{special.group(1)}-Mega-{special.group(2)}")
            names.add(f"{special.group(1)} Mega {special.group(2)}")
        if canonical.endswith("(Female)") or canonical.endswith("(Male)"):
            sex = "F" if canonical.endswith("(Female)") else "M"
            names.add(base + "-" + sex + "-Mega")
            names.add(base + " " + sex + " Mega")
    return {mechanic_id(name) for name in names}
