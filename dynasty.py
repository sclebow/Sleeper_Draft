"""Relative dynasty estimates from NFL draft capital and league-scored player history."""

from collections import Counter, defaultdict
from io import BytesIO

import pandas as pd

from top_scorers import FLEX_SLOTS, NON_STARTING_SLOTS, eligible_positions, roster_player_ids, starting_slots


# Modeling assumptions, not historical retirement ages or trade prices.
HALF_VALUE_AGE = {"QB": 34, "RB": 28, "WR": 31, "TE": 32, "K": 36}
DRAFT_GAMES = 3  # In full-weight current-season games.
TIER_MINIMUMS = {
    "1 - Elite": 80,
    "2 - Core": 60,
    "3 - Solid": 40,
    "4 - Depth": 20,
    "5 - Fringe": 0,
}


def draft_profiles(content):
    # draft_pick is the pick within the round; draft_ovr is the overall NFL pick.
    types = {"sleeper_id": str, "draft_ovr": float, "age": float}
    data = pd.read_csv(BytesIO(content), usecols=list(types), dtype=types)
    data = data.dropna(subset=["sleeper_id"]).drop_duplicates("sleeper_id", keep=False)
    if not data["draft_ovr"].gt(0).any():
        raise ValueError("No NFL draft picks matched to Sleeper IDs.")
    return {
        row.sleeper_id: (
            int(row.draft_ovr) if row.draft_ovr > 0 else None,
            int(row.age) if row.age > 0 else None,
        )
        for row in data.itertuples()
    }


def fit_retention(seasons, positions):
    """Backtest annual retention against each player's next appearance, oldest season first."""
    samples = defaultdict(list)
    previous, older = {}, {}
    for season in seasons:
        running = {}
        for week in season:
            for pid, score in week.items():
                if pid not in positions:
                    continue
                points, games = running.get(pid, (0, 0))
                if games and (pid in previous or pid in older):
                    # Every candidate, including current-season-only, predicts the same games.
                    sample = (points, games, *previous.get(pid, (0, 0)), *older.get(pid, (0, 0)), score)
                    for position in positions[pid]:
                        samples[position].append(sample)
                running[pid] = points + score, games + 1
        older, previous = previous, running

    trends = {}
    for position in sorted({pos for group in positions.values() for pos in group}):
        rows = samples[position]
        if not rows:
            trends[position] = (1.0, 0)
            continue
        points, games, last, last_gp, prior, prior_gp, actual = pd.DataFrame(rows).to_numpy().T

        def error(rate):
            weighted = points + rate * last + rate**2 * prior
            count = games + rate * last_gp + rate**2 * prior_gp
            return round(abs(weighted / count - actual).mean(), 10)

        # Retain more history on a tie, including when all scores are identical.
        rates = (percent / 100 for percent in range(100, -1, -1))
        trends[position] = (min(rates, key=error), len(rows))
    return trends


def position_value(position, age, capital, points, games, benchmark):
    # Draft capital gives way to actual production, including zero-point games.
    production = max(0, points) / benchmark if benchmark else 0
    value = (production + DRAFT_GAMES * capital) / (games + DRAFT_GAMES)
    if age and position != "DEF":
        value /= 1 + 2 ** ((age - HALF_VALUE_AGE.get(position, 31)) / 3)
    return value


def dynasty_rankings(players, rosters, slots, profiles, current, previous, older):
    """Rank before filtering, so selecting a roster never changes the valuation pool."""
    if not rosters:
        raise ValueError("No league rosters returned. Cannot determine fantasy ownership.")
    owners = {pid: roster["roster_id"] for roster in rosters for pid in roster_player_ids(roster)}
    eligible = {pos for slot in starting_slots(slots) for pos in eligible_positions(slot)}
    # Flex slots determine who can appear, never which positions set a player's value.
    positions = {}
    pool = {}
    for pid, player in players.items():
        real = sorted(set(player["positions"]) - FLEX_SLOTS.keys() - NON_STARTING_SLOTS)
        if not real:
            if pid not in owners:
                continue
            real = ["Unknown"]
        # Include former players in training even when no longer in the dynasty pool.
        positions[pid] = real
        if pid in owners or player.get("active") is not False or player["team"]:
            pool[pid] = real

    trends = fit_retention((older, previous, current), positions)
    points, weighted_games, appearances = Counter(), Counter(), Counter()
    for lag, history in enumerate((current, previous, older)):
        for week in history:
            for pid, score in week.items():
                if pid not in pool:
                    continue
                appearances[pid] += 1
                for position in pool[pid]:
                    rate, _ = trends[position]
                    weight = rate**lag
                    weighted_games[pid, position] += weight
                    points[pid, position] += weight * score

    by_position = defaultdict(list)
    for (pid, position), total in points.items():
        if total > 0:
            by_position[position].append((pid, position))

    # Select the reference players by total production, not one-game PPG outliers.
    benchmarks = {}
    for position, ids in by_position.items():
        leaders = sorted(ids, key=points.get, reverse=True)[:len(rosters)]
        benchmarks[position] = sum(points[p] for p in leaders) / sum(weighted_games[p] for p in leaders)

    rows = []
    used_positions = set()
    for pid, real in pool.items():
        if pid not in owners and eligible.isdisjoint(real):
            continue
        used_positions.update(real)
        player = players[pid]
        pick, profile_age = profiles.get(pid, (None, None))
        age = player.get("age") or profile_age
        capital = 64 / (63 + pick) if pick else 0
        values = {
            pos: position_value(
                pos, age, capital, points[pid, pos], weighted_games[pid, pos], benchmarks.get(pos)
            )
            for pos in real
        }
        best = max(values, key=values.get)
        score = round(100 * values[best], 2)
        games = weighted_games[pid, best]
        rows.append({
            "Player": player["name"],
            "Pos": "/".join(real),
            "Best pos": best,
            "NFL Team": player["team"] or "No NFL team",
            "Roster": owners.get(pid),
            "Dynasty value": score,
            "Tier": next(label for label, minimum in TIER_MINIMUMS.items() if score >= minimum),
            "Age": age,
            "NFL pick": pick,
            "GP": appearances[pid],
            "Weighted Pts/G": round(points[pid, best] / games, 2) if games else None,
            "Pos benchmark": round(benchmarks[best], 2) if best in benchmarks else None,
        })
    if not rows:
        raise ValueError("No players found for this league's roster positions.")
    rankings = pd.DataFrame(rows).convert_dtypes()
    rankings = rankings.sort_values(["Dynasty value", "Player"], ascending=[False, True])
    rankings.insert(0, "Rank", rankings["Dynasty value"].rank(method="min", ascending=False).astype(int))
    return rankings, {pos: trend for pos, trend in trends.items() if pos in used_positions}
