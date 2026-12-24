"""Relative dynasty estimates from NFL draft capital and league-scored player history."""

from collections import Counter, defaultdict
from io import BytesIO

import pandas as pd

from top_scorers import eligible_positions, roster_player_ids, starting_slots


# Modeling assumptions, not historical retirement ages or trade prices.
HALF_VALUE_AGE = {"QB": 34, "RB": 28, "WR": 31, "TE": 32, "K": 36}
DRAFT_GAMES = 6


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


def dynasty_rankings(players, rosters, slots, profiles, current, previous):
    """Rank before filtering, so selecting a roster never changes the valuation pool."""
    if not rosters:
        raise ValueError("No league rosters returned. Cannot determine fantasy ownership.")
    owners = {pid: roster["roster_id"] for roster in rosters for pid in roster_player_ids(roster)}
    eligible = {pos for slot in starting_slots(slots) for pos in eligible_positions(slot)}
    points, weighted_games, appearances = Counter(), Counter(), Counter()
    for history, weight in ((current, 2), (previous, 1)):
        for week in history:
            for pid, score in week.items():
                appearances[pid] += 1
                weighted_games[pid] += weight
                points[pid] += weight * score

    pool = {}
    by_position = defaultdict(list)
    for pid, player in players.items():
        if pid not in owners and player.get("active") is False and not player["team"]:
            continue
        positions = [pos for pos in player["positions"] if pos in eligible]
        if not positions and pid not in owners:
            continue
        position = (positions or player["positions"] or ["Unknown"])[0]
        pool[pid] = position
        if points[pid] > 0:
            by_position[position].append(pid)

    # Select the reference players by total production, not one-game PPG outliers.
    benchmarks = {}
    for position, ids in by_position.items():
        leaders = sorted(ids, key=points.get, reverse=True)[:len(rosters)]
        benchmarks[position] = sum(points[p] for p in leaders) / sum(weighted_games[p] for p in leaders)

    rows = []
    for pid, position in pool.items():
        player = players[pid]
        pick, profile_age = profiles.get(pid, (None, None))
        age = player.get("age") or profile_age
        benchmark = benchmarks.get(position)
        # Draft capital starts as six games of evidence. Actual production takes
        # over with experience, including games in which a player scored zero.
        capital = 64 / (63 + pick) if pick else 0
        production = max(0, points[pid]) / benchmark if benchmark else 0
        games = weighted_games[pid]
        value = (production + DRAFT_GAMES * capital) / (games + DRAFT_GAMES)
        if age and position != "DEF":
            value /= 1 + 2 ** ((age - HALF_VALUE_AGE.get(position, 31)) / 3)
        rows.append({
            "Player": player["name"],
            "Pos": "/".join(player["positions"]),
            "NFL Team": player["team"] or "No NFL team",
            "Roster": owners.get(pid),
            "Dynasty value": round(100 * value, 2),
            "Age": age,
            "NFL pick": pick,
            "GP": appearances[pid],
            "Weighted Pts/G": round(points[pid] / games, 2) if games else None,
        })
    if not rows:
        raise ValueError("No players found for this league's roster positions.")
    rankings = pd.DataFrame(rows).convert_dtypes()
    rankings = rankings.sort_values(["Dynasty value", "Player"], ascending=[False, True])
    rankings.insert(0, "Rank", rankings["Dynasty value"].rank(method="min", ascending=False).astype(int))
    return rankings
