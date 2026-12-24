"""Relative dynasty estimates from NFL draft capital, age and league-scored player history."""

from collections import Counter, defaultdict
from io import BytesIO

import numpy as np
import pandas as pd

from lineup import is_available
from top_scorers import FLEX_SLOTS, NON_STARTING_SLOTS, eligible_positions, roster_player_ids, starting_slots


DRAFT_GAMES = 3  # In full-weight current-season games.
AGE_HORIZON = 10  # Future seasons considered by the age factor.
MIN_AGE_SAMPLES = 20  # Consecutive-season comparisons needed to fit a position's age curve.
MIN_SEASON_GAMES = 4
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


def season_games(history):
    totals = defaultdict(lambda: [0, 0])
    for week in history:
        for pid, score in week.items():
            totals[pid][0] += score
            totals[pid][1] += 1
    return totals


def fit_aging(seasons, positions, ages, benchmarks):
    """Seasons newest first. Fit next-season production from current production and age."""
    totals = [season_games(history) for history in seasons]
    samples = defaultdict(list)
    for lag in range(1, len(totals)):
        later = totals[lag - 1]
        for pid, (points, games) in totals[lag].items():
            if pid not in later or pid not in positions or not ages.get(pid):
                continue
            next_points, next_games = later[pid]
            if min(games, next_games) < MIN_SEASON_GAMES:
                continue
            weight = 2 * games * next_games / (games + next_games)
            for position in positions[pid]:
                if benchmarks.get(position):
                    scale = benchmarks[position]
                    samples[position].append((
                        points / games / scale, next_points / next_games / scale, ages[pid] - lag, weight
                    ))

    curves, counts = {}, {position: len(rows) for position, rows in samples.items()}
    for position, rows in samples.items():
        if len(rows) < MIN_AGE_SAMPLES:
            continue
        level, following, age, weight = np.array(rows, dtype=float).T
        root = np.sqrt(weight)
        design = np.column_stack([np.ones_like(level), level, age]) * root[:, None]
        # Controlling for current production keeps regression to the mean out of the age effect.
        (intercept, persistence, slope), _, rank, _ = np.linalg.lstsq(design, following * root, rcond=None)
        average = np.average(level, weights=weight)
        if rank < 3 or average <= 0:
            continue
        curves[position] = {
            # Expected yearly change for an average player, as a share of their production.
            "base": float((intercept + (persistence - 1) * average) / average),
            "slope": float(slope / average),
            "persistence": float(persistence),
            "ages": (float(age.min()), float(age.max())),
        }
    return curves, counts


def peak_age(curve):
    """Age at which an average player's expected yearly change turns negative."""
    return -curve["base"] / curve["slope"] if curve["slope"] < 0 else None


def age_factor(curve, future_weight, age):
    """Weighted average of projected production over future seasons, relative to now."""
    if not curve or not age or future_weight <= 0:
        return 1.0
    low, high = curve["ages"]
    level = total = weights = 1.0
    for year in range(1, AGE_HORIZON + 1):
        # Hold the yearly change constant beyond the ages seen in the data.
        level += curve["base"] + curve["slope"] * min(max(age + year - 1, low), high)
        total += future_weight**year * max(0.0, level)
        weights += future_weight**year
    return total / weights


def production_value(capital, points, games, benchmark):
    # Draft capital gives way to actual production, including zero-point games.
    production = max(0, points) / benchmark if benchmark else 0
    return (production + DRAFT_GAMES * capital) / (games + DRAFT_GAMES)


def weekly_replacements(histories, positions, free_agents, trends):
    """Measure how often today's waiver pool matched the weekly leaders at each position."""
    weeks, hits, quality = Counter(), Counter(), Counter()
    for lag, history in enumerate(histories):
        for week in history:
            scores = defaultdict(list)
            best_free = Counter()
            for pid, score in week.items():
                if score <= 0:
                    continue
                for pos in positions.get(pid, ()):
                    scores[pos].append(score)
                    if pid in free_agents:
                        best_free[pos] = max(best_free[pos], score)
            for pos, results in scores.items():
                if len(results) < 5:
                    continue
                weight = trends[pos][0] ** lag
                weeks[pos] += weight
                best = best_free[pos]
                # Ties for fifth count; multiple free agents still represent just one week.
                if best and sum(score > best for score in results) < 5:
                    hits[pos] += weight
                    quality[pos] += weight * (best / max(results))
    return {
        pos: (hits[pos] / total, quality[pos] / total)
        for pos, total in weeks.items() if total
    }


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

    histories = (current, previous, older)
    trends = fit_retention(reversed(histories), positions)
    free_agents = {
        pid for pid in pool if pid not in owners and players[pid]["team"] and is_available(players[pid])
    }
    weekly = weekly_replacements(histories, positions, free_agents, trends)
    points, weighted_games, appearances = Counter(), Counter(), Counter()
    for lag, history in enumerate(histories):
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
    benchmarks, replacement, scarcity = {}, {}, {}
    team_count = len(rosters)
    for position, ids in by_position.items():
        ranked = sorted(ids, key=points.get, reverse=True)
        leaders = ranked[:team_count]
        benchmarks[position] = sum(points[p] for p in leaders) / sum(weighted_games[p] for p in leaders)

        # Compare like ranks. Missing replacements contribute zero, not a smaller denominator.
        free = [key for key in ranked if key[0] in free_agents]
        replacement[position] = sum(
            points[agent] / points[leader] for agent, leader in zip(free, leaders)
        ) / team_count
        # Discount the remaining premium when waivers also produce weekly standouts.
        weekly_level = weekly[position][1] if position in weekly else 0
        scarcity[position] = (1 - replacement[position]) * (1 - weekly_level)

    ages = {}
    for pid in positions:
        age = players[pid].get("age") or profiles.get(pid, (None, None))[1]
        if age:
            ages[pid] = age
    curves, counts = fit_aging(histories, positions, ages, benchmarks)

    # Age matters less where free agents score like starters or production doesn't persist.
    future_weights = {}
    for position, curve in curves.items():
        persistence = min(max(curve["persistence"], 0), 1)
        future_weights[position] = (1 - replacement.get(position, 0)) * persistence

    rows = []
    used_positions = set()
    for pid, real in pool.items():
        if pid not in owners and eligible.isdisjoint(real):
            continue
        used_positions.update(real)
        player = players[pid]
        pick, _ = profiles.get(pid, (None, None))
        age = ages.get(pid)
        capital = 64 / (63 + pick) if pick else 0
        factors, values = {}, {}
        for pos in real:
            factors[pos] = 1.0 if pos == "DEF" else age_factor(curves.get(pos), future_weights.get(pos, 0), age)
            base = production_value(capital, points[pid, pos], weighted_games[pid, pos], benchmarks.get(pos))
            values[pos] = factors[pos] * base * scarcity.get(pos, 1)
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
            "Waiver discount": round(1 - scarcity.get(best, 1), 4),
            "Tier": next(label for label, minimum in TIER_MINIMUMS.items() if score >= minimum),
            "Age": age,
            "Age factor": round(factors[best], 3),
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
    age_model = {
        position: {
            "samples": counts.get(position, 0),
            "peak": peak_age(curves[position]) if position in curves else None,
            "ages": curves[position]["ages"] if position in curves else None,
            "persistence": curves[position]["persistence"] if position in curves else None,
            "replacement": replacement.get(position),
            "top_five_rate": weekly[position][0] if position in weekly else None,
            "weekly_level": weekly[position][1] if position in weekly else None,
            "discount": 1 - scarcity.get(position, 1),
            "future_weight": future_weights.get(position, 0),
        }
        for position in sorted(used_positions)
    }
    return rankings, {pos: trend for pos, trend in trends.items() if pos in used_positions}, age_model
