"""Validated public battle state shared by damage and speed calculations."""

from __future__ import annotations

from dataclasses import dataclass

from .builds import TYPES

WEATHERS = frozenset({"rain", "primordialsea", "sun", "sand", "snow"})
TERRAINS = frozenset({"electric", "grassy", "misty", "psychic"})
STATUSES = frozenset({"brn", "par", "psn", "tox", "slp", "frz"})
_STATUS_ALIASES = {
    "burn": "brn", "burned": "brn", "paralysis": "par", "paralyzed": "par",
    "poison": "psn", "poisoned": "psn", "badlypoisoned": "tox", "sleep": "slp",
    "asleep": "slp", "freeze": "frz", "frozen": "frz",
}


@dataclass(frozen=True)
class BattleContext:
    """Only public, caller-declared field state; no hidden-state inference."""

    weather: str | None = None
    field_abilities: tuple[str, ...] = ()
    terrain: str | None = None
    attacker_tera_type: str | None = None
    defender_tera_type: str | None = None
    attacker_grounded: bool | None = None
    defender_grounded: bool | None = None
    defender_screen: bool = False
    attacker_tailwind: bool = False
    defender_tailwind: bool = False
    trick_room: bool = False
    attacker_paralyzed: bool = False
    defender_paralyzed: bool = False
    attacker_status: str | None = None
    defender_status: str | None = None
    attacker_flash_fire: bool = False
    attacker_slow_start_active: bool = True   # Slow Start holders: first 5 turns after entry
    defender_slow_start_active: bool = True
    attacker_defense_stage: int = 0
    attacker_attack_stage: int = 0
    attacker_special_attack_stage: int = 0
    attacker_special_defense_stage: int = 0
    defender_attack_stage: int = 0
    defender_defense_stage: int = 0
    defender_special_attack_stage: int = 0
    defender_special_defense_stage: int = 0
    attacker_speed_stage: int = 0
    defender_speed_stage: int = 0
    attacker_accuracy_stage: int = 0
    defender_evasion_stage: int = 0
    attacker_critical_stage: int = 0

    def __post_init__(self) -> None:
        if type(self.attacker_critical_stage) is not int or not 0 <= self.attacker_critical_stage <= 3:
            raise ValueError("attacker_critical_stage must be an integer from 0 to 3")
        if not isinstance(self.field_abilities, tuple) or not all(
            isinstance(ability, str) and ability.strip() for ability in self.field_abilities
        ):
            raise ValueError("field_abilities must be a tuple of nonempty Ability names")
        for field, allowed in (("weather", WEATHERS), ("terrain", TERRAINS)):
            value = getattr(self, field)
            if value is not None and value.casefold() not in allowed:
                raise ValueError(f"invalid {field} {value!r}; expected one of {sorted(allowed)}")
            if value is not None:
                object.__setattr__(self, field, value.casefold())
        for field in ("attacker_tera_type", "defender_tera_type"):
            value = getattr(self, field)
            if value is not None and value.capitalize() not in TYPES:
                raise ValueError(f"invalid {field} {value!r}; Stellar is not supported by the stateless calculator")
            if value is not None:
                object.__setattr__(self, field, value.capitalize())
        for field in ("attacker_status", "defender_status"):
            value = getattr(self, field)
            if value is None:
                continue
            normalized = _STATUS_ALIASES.get(value.casefold(), value.casefold())
            if normalized not in STATUSES:
                raise ValueError(f"invalid {field} {value!r}; expected one of {sorted(STATUSES)}")
            object.__setattr__(self, field, normalized)
        for role in ("attacker", "defender"):
            explicit = getattr(self, f"{role}_paralyzed")
            status = getattr(self, f"{role}_status")
            if explicit and status not in {None, "par"}:
                raise ValueError(f"{role}_paralyzed conflicts with {role}_status={status!r}")
            if status == "par":
                object.__setattr__(self, f"{role}_paralyzed", True)
        for field in (
            "attacker_defense_stage", "attacker_attack_stage", "attacker_special_attack_stage",
            "attacker_special_defense_stage", "defender_attack_stage", "defender_defense_stage",
            "defender_special_attack_stage", "defender_special_defense_stage",
            "attacker_speed_stage", "defender_speed_stage",
            "attacker_accuracy_stage", "defender_evasion_stage",
        ):
            value = getattr(self, field)
            if type(value) is not int or not -6 <= value <= 6:
                raise ValueError(f"{field} must be an integer from -6 to 6")
