"""Reusable, regulation-aware domain services for Pokémon Champions VGC."""

from .regulations import Regulation, RegulationRepository
from .mechanics import MechanicsCatalog
from .battle import BattleEngine, effectiveness

__all__ = ["BattleEngine", "MechanicsCatalog", "Regulation", "RegulationRepository", "effectiveness"]
