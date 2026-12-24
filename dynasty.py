"""Relative dynasty estimates from NFL draft capital, age and league-scored player history."""

from collections import Counter, defaultdict
from io import BytesIO
from statistics import median
from typing import NamedTuple

import numpy as np
import pandas as pd

from lineup import is_available
from top_scorers import eligible_positions, lineup_slots, on_nfl_roster, roster_player_ids, starting_slots


DRAFT_GAMES = 3  # In full-weight current-season games.
AGE_HORIZON = 10  # Future seasons considered by the age factor.
MIN_AGE_SAMPLES = 20  # Consecutive-season comparisons needed to fit a position's age curve.
MIN_SEASON_GAMES = 4
DEVELOPMENT_YEARS = 4
TIER_MINIMUMS = {
    "1 - Elite": 80,
    "2 - Core": 60,
    "3 - Solid": 40,
    "4 - Depth": 20,
    "5 - Fringe": 0,
}


class DraftProfile(NamedTuple):
    pick: int | None
    age: int | None
    year: int | None


def draft_capital(pick):
    """Draft credit relative to the first overall pick; undrafted or unmatched players get none."""
    return 64 / (63 + pick) if pick else 0


class Trend(NamedTuple):
    years: int
    rate: float
    samples: int
    error: float | None
    latest_lag: int | None = 0

    def weight(self, lag):
        if self.latest_lag is None:
            return 0
        distance = lag - self.latest_lag
        return self.rate**distance if 0 <= distance <= self.years else 0


def draft_profiles(content):
    # draft_pick is the pick within the round; draft_ovr is the overall NFL pick.
    types = {"sleeper_id": str, "draft_ovr": float, "age": float, "draft_year": float}
    data = pd.read_csv(BytesIO(content), usecols=list(types), dtype=types)
    data = data.dropna(subset=["sleeper_id"]).drop_duplicates("sleeper_id", keep=False)
    if not data["draft_ovr"].gt(0).any():
        raise ValueError("No NFL draft picks matched to Sleeper IDs.")
    return {
        row.sleeper_id: DraftProfile(
            int(row.draft_ovr) if row.draft_ovr > 0 else None,
            int(row.age) if row.age > 0 else None,
            int(row.draft_year) if row.draft_year > 0 else None,
        )
        for row in data.itertuples()
    }


def league_positions(players, slots):
    eligible = {pos for slot in starting_slots(slots) for pos in eligible_positions(slot)}
    return {
        pid: sorted(real) for pid, player in players.items()
        if (real := eligible.intersection(player["positions"]))
    }


def starter_counts(slots, team_count, positions):
    dedicated = Counter(lineup_slots(slots))
    return {pos: team_count * max(1, dedicated[pos]) for pos in positions}


def fit_retention(seasons, positions):
    """Backtest lookback and decay on the same next-game targets, oldest season first."""
    seasons = tuple(seasons)
    samples = defaultdict(list)
    latest = {}
    past = []
    for index, season in enumerate(seasons):
        running = {}
        for week in season:
            for pid, score in week.items():
                if pid not in positions or not score:
                    continue
                points, games = running.get(pid, (0, 0))
                if games and any(pid in year for year in past):
                    sample = [score, points, games]
                    for year in reversed(past):
                        sample.extend(year.get(pid, (0, 0)))
                    # Pad only the oldest lags so missing seasons keep their calendar distance.
                    sample.extend([0, 0] * (len(seasons) - 1 - len(past)))
                    for position in positions[pid]:
                        samples[position].append(sample)
                running[pid] = points + score, games + 1
        # Before the season starts, even a zero-year window needs a scoring baseline.
        for pid in running:
            for pos in positions[pid]:
                latest[pos] = len(seasons) - 1 - index
        past.append(running)

    trends = {}
    for position in sorted({pos for group in positions.values() for pos in group}):
        rows = samples[position]
        if not rows:
            trends[position] = Trend(1, 1.0, 0, None, latest.get(position))
            continue
        actual, points, games, *lags = np.asarray(rows, dtype=float).T
        error = round(float(abs(points / games - actual).mean()), 10)
        best = (error, 0, 0)
        for percent in range(100, 0, -1):
            rate = percent / 100
            weighted, count = points.copy(), games.copy()
            for years, (prior, prior_gp) in enumerate(zip(lags[::2], lags[1::2]), 1):
                weighted += rate**years * prior
                count += rate**years * prior_gp
                error = round(float(abs(weighted / count - actual).mean()), 10)
                # Prefer fewer years on a tie, then less decay within the window.
                best = min(best, (error, years, -rate))
        error, years, negative_rate = best
        trends[position] = Trend(years, -negative_rate, len(rows), error, latest[position])
    return trends


def season_games(history):
    totals = defaultdict(lambda: [0, 0])
    for week in history:
        for pid, score in week.items():
            if not score:
                continue
            totals[pid][0] += score
            totals[pid][1] += 1
    return totals


def position_development(players, slots, team_count, profiles, history):
    """Compare complete draft cohorts, including players who never scored."""
    positions = league_positions(players, slots)
    counts = starter_counts(slots, team_count, {pos for group in positions.values() for pos in group})
    starters = defaultdict(set)
    for year, weeks in history.items():
        scores = defaultdict(dict)
        for pid, (total, _) in season_games(weeks).items():
            for pos in positions.get(pid, ()):
                if total > 0:
                    scores[pos][pid] = round(total, 2)
        for pos, totals in scores.items():
            cutoff = sorted(totals.values(), reverse=True)[:counts[pos]][-1]
            starters[year, pos] = {pid for pid, score in totals.items() if score >= cutoff}

    cohorts = defaultdict(list)
    for pid, profile in profiles.items():
        if not profile.pick or not profile.year:
            continue
        years = range(profile.year, profile.year + DEVELOPMENT_YEARS)
        for pos in positions.get(pid, ()):
            if not all((year, pos) in starters for year in years):
                continue
            first = next((i for i, year in enumerate(years, 1) if pid in starters[year, pos]), None)
            cohorts[pos].append(first)

    rows = []
    for pos, outcomes in sorted(cohorts.items()):
        hits = [year for year in outcomes if year]
        rows.append({
            "Position": pos,
            "Drafted": len(outcomes),
            "Median breakout year": median(hits) if hits else None,
            "Year 2+ among breakouts": (len(hits) - hits.count(1)) / len(hits) if hits else None,
            **{f"Year {i}": hits.count(i) for i in range(1, DEVELOPMENT_YEARS + 1)},
            "No breakout": len(outcomes) - len(hits),
        })
    return pd.DataFrame(rows)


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
    persistence = min(max(curve["persistence"], 0), 1)
    level = total = weights = 1.0
    for year in range(1, AGE_HORIZON + 1):
        # Only the fitted share of last year's deviation from average carries forward.
        change = curve["base"] + curve["slope"] * min(max(age + year - 1, low), high)
        level = max(0.0, 1 + change + persistence * (level - 1))
        total += future_weight**year * level
        weights += future_weight**year
    return total / weights


def production_value(capital, points, games, benchmark, observed_games):
    # Aging out of the scoring window must not restore a veteran's rookie draft credit.
    production = max(0, points) / benchmark if benchmark else 0
    return production / (games + DRAFT_GAMES) + DRAFT_GAMES * capital / (observed_games + DRAFT_GAMES)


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
                weight = trends[pos].weight(lag)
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


def dynasty_rankings(players, rosters, slots, profiles, *histories):
    """Return overall rankings indexed by Sleeper ID. Histories are newest first, with [] for missing years."""
    if not rosters:
        raise ValueError("No league rosters returned. Cannot determine fantasy ownership.")
    owners = {pid: roster["roster_id"] for roster in rosters for pid in roster_player_ids(roster)}
    # Former players still inform historical models, never today's rankings or benchmarks.
    positions = league_positions(players, slots)
    pool = {pid: real for pid, real in positions.items() if on_nfl_roster(players[pid])}
    trends = fit_retention(reversed(histories), positions)
    counts = starter_counts(slots, len(rosters), trends)
    free_agents = {
        pid for pid in pool if pid not in owners and is_available(players[pid])
    }
    weekly = weekly_replacements(histories, positions, free_agents, trends)
    points, weighted_games, appearances = Counter(), Counter(), Counter()
    observed_games = Counter()
    for lag, history in enumerate(histories):
        for week in history:
            for pid, score in week.items():
                if pid not in pool or not score:
                    continue
                observed_games[pid] += 1
                for position in pool[pid]:
                    weight = trends[position].weight(lag)
                    if not weight:
                        continue
                    appearances[pid, position] += 1
                    weighted_games[pid, position] += weight
                    points[pid, position] += weight * score

    by_position = defaultdict(list)
    for (pid, position), total in points.items():
        if total > 0:
            by_position[position].append((pid, position))

    # Select the reference players by total production, not one-game PPG outliers.
    benchmarks, replacement, scarcity = {}, {}, {}
    for position, ids in by_position.items():
        limit = counts[position]
        ranked = sorted(ids, key=points.get, reverse=True)
        leaders = ranked[:limit]
        cutoff = round(points[leaders[-1]], 10)
        peers = [key for key in ranked if round(points[key], 10) >= cutoff]
        benchmarks[position] = sum(points[p] for p in peers) / sum(weighted_games[p] for p in peers)

        # Compare like ranks. Missing replacements contribute zero, not a smaller denominator.
        free = [key for key in ranked if key[0] in free_agents]
        replacement[position] = sum(
            points[agent] / points[leader] for agent, leader in zip(free, leaders)
        ) / limit
        # Discount the remaining premium when waivers also produce weekly standouts.
        weekly_level = weekly[position][1] if position in weekly else 0
        scarcity[position] = (1 - replacement[position]) * (1 - weekly_level)

    ages = {}
    for pid in positions:
        age = players[pid].get("age") or (profiles[pid].age if pid in profiles else None)
        if age:
            ages[pid] = age
    curves, age_samples = fit_aging(histories, positions, ages, benchmarks)

    # Age matters less where free agents score like starters or production doesn't persist.
    future_weights = {}
    for position, curve in curves.items():
        persistence = min(max(curve["persistence"], 0), 1)
        future_weights[position] = (1 - replacement.get(position, 0)) * persistence

    rows = {}
    used_positions = set()
    for pid, real in pool.items():
        used_positions.update(real)
        player = players[pid]
        pick = profiles[pid].pick if pid in profiles else None
        age = ages.get(pid)
        capital = draft_capital(pick)
        factors, values = {}, {}
        for pos in real:
            factors[pos] = 1.0 if pos == "DEF" else age_factor(curves.get(pos), future_weights.get(pos, 0), age)
            base = production_value(
                capital, points[pid, pos], weighted_games[pid, pos], benchmarks.get(pos), observed_games[pid]
            )
            values[pos] = factors[pos] * base * scarcity.get(pos, 1)
        best = max(values, key=values.get)
        score = round(100 * values[best], 2)
        games = weighted_games[pid, best]
        rows[pid] = {
            "Player": player["name"],
            "Pos": "/".join(real),
            "Best pos": best,
            "NFL Team": player["team"],
            "Roster": owners.get(pid),
            "Dynasty value": score,
            "Waiver discount": round(1 - scarcity.get(best, 1), 4),
            "Tier": next(label for label, minimum in TIER_MINIMUMS.items() if score >= minimum),
            "Age": age,
            "Age factor": round(factors[best], 3),
            "NFL pick": pick,
            "GP": appearances[pid, best],
            "Weighted Pts/G": round(points[pid, best] / games, 2) if games else None,
            "Pos benchmark": round(benchmarks[best], 2) if best in benchmarks else None,
        }
    if not rows:
        raise ValueError("No players found for this league's roster positions.")
    rankings = pd.DataFrame.from_dict(rows, orient="index").convert_dtypes()
    rankings = rankings.sort_values(["Dynasty value", "Player"], ascending=[False, True])
    rankings.insert(0, "Rank", rankings["Dynasty value"].rank(method="min", ascending=False).astype(int))
    age_model = {
        position: {
            "samples": age_samples.get(position, 0),
            "starters": counts[position],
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
