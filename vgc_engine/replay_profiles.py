"""Regulation-neutral replay profile loading for domain and adapters."""

import json
from pathlib import Path
import re


PROFILES_DIR = Path(__file__).resolve().parents[1] / "data" / "replay_profiles"
PROFILE_KEYS = ("regulation_id", "showdown_format", "folder", "replay_dirs", "teams_dir", "meta_dir",
                "findings_doc", "game_type", "transformation")
TRANSFORMATIONS = ("mega", "tera", "none")


def load_profile(regulation_id: str, profiles_dir: Path = PROFILES_DIR) -> dict:
    path = Path(profiles_dir) / f"{regulation_id}.json"
    if not path.exists():
        raise ValueError(f"Sin perfil de replays para {regulation_id}: falta {path}")
    profile = json.loads(path.read_text(encoding="utf-8"))
    missing = [key for key in PROFILE_KEYS if key not in profile]
    if missing or profile["regulation_id"] != regulation_id:
        raise ValueError(f"Perfil invalido {path}: faltan {missing} o regulation_id no coincide")
    if profile["transformation"] not in TRANSFORMATIONS:
        raise ValueError(f"Perfil {path}: transformation '{profile['transformation']}' no soportada "
                         f"({', '.join(TRANSFORMATIONS)})")
    return {**profile, "showdown_format": re.sub(r"[^a-z0-9]", "", profile["showdown_format"].lower())}
