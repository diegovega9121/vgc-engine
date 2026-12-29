"""Exact damage distributions: 16 rolls x critical hit x hit count x accuracy, as integer weights.

Weights are integers over an explicit denominator so the convolution stays exact without per-step Fractions;
callers turn the few numbers they report into ``fractions.Fraction``.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
import math

Weights = tuple[int, dict[int, int]]   # (denominator, {damage: numerator})


def hit_weights(normal: tuple[int, ...], critical: tuple[int, ...], chance: Fraction) -> Weights:
    """One hit: a uniformly random roll, critical with probability ``chance``."""
    out: dict[int, int] = defaultdict(int)
    for rolls, weight in ((normal, chance.denominator - chance.numerator), (critical, chance.numerator)):
        if weight:
            for damage, count in Counter(rolls).items():
                out[damage] += count * weight
    return len(normal) * chance.denominator, dict(out)


def total_damage(hits: list[Weights], hit_counts: dict[int, Fraction], cap: int, *,
                 first_hit_cap: int | None = None) -> Weights:
    """Total damage over a random number of hits, capped at ``cap`` (the target's HP: damage past 0 is lost).

    ``first_hit_cap`` models Focus Sash / Sturdy at full HP: the first hit leaves at least 1 HP.
    """
    longest = max(hit_counts)
    full = math.prod(denominator for denominator, _ in hits[:longest])
    counts_denominator = math.lcm(*(p.denominator for p in hit_counts.values()))
    out: dict[int, int] = defaultdict(int)
    totals, denominator = {0: 1}, 1   # shared prefix: hit counts 2..5 extend the same convolution
    for index in range(longest):
        limit = min(cap, first_hit_cap) if index == 0 and first_hit_cap is not None else cap
        hit_denominator, weights = hits[index]
        step: dict[int, int] = defaultdict(int)
        for previous, w in totals.items():
            for damage, v in weights.items():
                step[min(limit, previous + damage)] += w * v
        totals, denominator = step, denominator * hit_denominator
        if count_p := hit_counts.get(index + 1):
            factor = count_p.numerator * (counts_denominator // count_p.denominator) * (full // denominator)
            for damage, w in totals.items():
                out[damage] += w * factor
    return full * counts_denominator, dict(out)



def hp_with_consumables(
    hits: list[Weights], hit_counts: dict[int, Fraction], current_hp: int, max_hp: int,
    *, sash: bool = False, sturdy: bool = False, berry: bool = False,
    healing: tuple[Fraction, Fraction] | None = None,
) -> tuple[int, dict[tuple[int, bool], int]]:
    """Resolve KO protection and HP-triggered recovery on each hit."""
    longest = max(hit_counts)
    full = math.prod(denominator for denominator, _ in hits[:longest])
    counts_denominator = math.lcm(*(p.denominator for p in hit_counts.values()))
    totals, denominator = {(current_hp, False): 1}, 1
    out: dict[tuple[int, bool], int] = defaultdict(int)
    for index in range(longest):
        hit_denominator, weights = hits[index]
        step: dict[tuple[int, bool], int] = defaultdict(int)
        for (hp, consumed), previous in totals.items():
            for damage, weight in weights.items():
                left = max(0, hp - damage)
                used = consumed or (berry and hp > left)
                if hp == max_hp and hp > 0 and damage >= hp and (sturdy or (sash and not consumed)):
                    left, used = 1, used or sash
                if healing and hp > left and not used and 0 < left <= max_hp * healing[0]:
                    left, used = min(max_hp, left + int(max_hp * healing[1])), True
                step[left, used] += previous * weight
        totals, denominator = step, denominator * hit_denominator
        if count_p := hit_counts.get(index + 1):
            factor = count_p.numerator * (counts_denominator // count_p.denominator) * (full // denominator)
            for state, w in totals.items():
                out[state] += w * factor
    return full * counts_denominator, dict(out)
