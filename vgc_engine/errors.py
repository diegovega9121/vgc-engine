"""Stable, machine-readable errors at the engine boundary."""


class VGCError(ValueError):
    code = "invalid_input"

    def __init__(self, message: str, candidates=()):
        super().__init__(message)
        self.candidates = tuple(candidates)


class PokemonNotFound(VGCError):
    code = "pokemon_not_found"


class PokemonBanned(VGCError):
    code = "pokemon_banned"


class MoveNotInMovepool(VGCError):
    code = "move_not_in_movepool"


class MoveBanned(VGCError):
    code = "move_banned"


class ItemNotFound(VGCError):
    code = "item_not_found"


class ItemBanned(VGCError):
    code = "item_banned"


class AbilityNotAvailable(VGCError):
    code = "ability_not_available"


class RegulationNotFound(VGCError):
    code = "regulation_not_found"


class MechanicNotAllowed(VGCError):
    code = "mechanic_not_allowed"


class UnsupportedMechanic(VGCError):
    code = "unsupported_mechanic"


class StateRequired(VGCError):
    code = "state_required"


class InvalidNature(VGCError):
    code = "invalid_nature"
