"""Compare whole packages independently from roster-specific starting lineup impact."""

from bisect import bisect_left
from itertools import combinations
from typing import NamedTuple


class Suggestion(NamedTuple):
    additions: tuple
    gap: int
    offsets: tuple = ()


def package_values(projections, capital):
    """Projected production over the common window, in hundredths of a value point."""
    forecasts = {pid: [p.value for p in yearly.values()] for pid, yearly in projections.items()}
    if capital:
        forecasts.update({key: list(yearly.values()) for key, yearly in capital.forecasts.items()})
    return {key: round(100 * sum(values)) for key, values in forecasts.items() if values}


def suggestions(gap, available, values, picks, other=()):
    """Find improving packages with up to three additions, including change for an overpay."""
    candidates = sorted(key for key in available if values.get(key, 0) > 0)
    change = sorted((values[key], key) for key in other if values.get(key, 0) > 0)
    best = {}

    def consider(assets, difference, offsets=()):
        remaining = abs(difference)
        if remaining >= gap:
            return
        package = assets + offsets
        pick_count = sum(key in picks for key in package)
        # Keep a player, a pick and a mixed package as distinct alternatives.
        category = bool(pick_count), pick_count < len(package), bool(offsets)
        previous = best.get(category)
        if not previous or (remaining, len(package)) < (previous.gap, len(previous.additions + previous.offsets)):
            best[category] = Suggestion(assets, remaining, offsets)

    for size in range(1, 4):
        for assets in combinations(candidates, size):
            extra = sum(values[key] for key in assets) - gap
            consider(assets, extra)
            if extra > 0 and change and size < 3:
                index = bisect_left(change, (extra,))
                for value, key in change[max(index - 1, 0):index + 1]:
                    if abs(extra - value) < extra:
                        consider(assets, extra - value, (key,))
    return sorted(best.values(), key=lambda offer: (offer.gap, len(offer.additions + offer.offsets)))
