"""Compare whole packages independently from roster-specific starting lineup impact."""

from bisect import bisect_left
from itertools import combinations
from typing import NamedTuple


class Suggestion(NamedTuple):
    additions: tuple
    gap: int
    offsets: tuple = ()


def package_values(projections, capital, start=None):
    """Projected production over the common window, in hundredths of a value point."""
    forecasts = {pid: [p.value for y, p in yearly.items() if start is None or y >= start]
                 for pid, yearly in projections.items()}
    if capital:
        forecasts.update({key: list(yearly.values()) for key, yearly in capital.forecasts.items()
                          if start is None or capital.picks[key].year >= start})
    return {key: round(100 * sum(values)) for key, values in forecasts.items() if values}


def suggestions(gap, available, values, picks, other=(), positions=None):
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
        if positions and len(package) == 1 and not pick_count:
            category += (tuple(positions[assets[0]]),)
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


def rank_by_need(offers, needs, team, other, sends, receives):
    """Prefer balancing options that close gaps for both teams, then combined relief and price."""
    ranked = []
    for offer in offers:
        gives = set(sends).union(offer.additions)
        gets = set(receives).union(offer.offsets)
        relief = {}
        for rid, outgoing, incoming in ((team, gives, gets), (other, gets, gives)):
            changes = needs.changes(rid, outgoing, incoming)
            relief[rid] = round(sum(row["Weighted relief"] for row in changes), 2) or 0
        ranked.append((offer, relief))
    return sorted(ranked, key=lambda item: (-min(item[1].values()), -sum(item[1].values()), item[0].gap))
