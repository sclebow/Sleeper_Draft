"""Season-long prediction accuracy and points allowed for Sleeper lineup slots."""

from collections import Counter, defaultdict

import pandas as pd

from top_scorers import (
    eligible_players,
    eligible_positions,
    lineup_slots,
    roster_player_ids,
    scoring_trend,
    season_totals,
    slot_label,
    top_scorers,
)


CANCELED = {"canceled", "cancelled"}
FINISHED = CANCELED | {"complete"}


def completed_weeks(schedule):
    weeks = {game["week"] for game in schedule if game["status"] == "complete"}
    unfinished = {game["week"] for game in schedule if game["status"] not in FINISHED}
    return sorted(weeks - unfinished)


def primary_position(player):
    positions = player["positions"]
    role = player.get("depth_chart_position")
    return role if role in positions else positions[0]


def depth_totals(schedule, weekly_matchups, players):
    """Use weekly scoring rank as a proxy for depth, not today's NFL depth chart."""
    teams = {}
    for game in schedule:
        if game["status"] == "complete":
            week, home, away = game["week"], game["home"], game["away"]
            teams[week, home] = away
            teams[week, away] = home

    totals = defaultdict(Counter)
    for week, results in weekly_matchups.items():
        scores = defaultdict(list)
        for pid, (opponent, points) in results.items():
            team = teams.get((week, opponent))
            if not team or pid not in players or not players[pid]["positions"]:
                continue
            # Negative points cannot represent a share of the team's production.
            if points > 0:
                scores[team, primary_position(players[pid])].append(points)
        for key, values in scores.items():
            for rank, points in enumerate(sorted(values, reverse=True), start=1):
                totals[key][rank] += points
    return dict(totals)


def starter_limits(roster_positions, team_count):
    """Flex pools include the dedicated starters who can also fill that flex."""
    starters = lineup_slots(roster_positions)
    return {
        slot: team_count * sum(
            set(eligible_positions(other)).issubset(eligible_positions(slot)) for other in starters
        )
        for slot in dict.fromkeys(starters)
    }


def starter_mask(averages, limit):
    # Equal point totals can differ by floating-point noise after averaging.
    return averages.round(10).rank(axis=1, method="min", ascending=False) <= limit


def prediction_windows(weekly_points, players, slots, limits=None):
    """Compare every lookback on the same player-weeks, using only earlier scores."""
    scores = pd.DataFrame.from_dict(weekly_points, orient="index").sort_index()
    if len(scores) < 2:
        return pd.DataFrame()

    scores = scores.reindex(range(1, scores.index.max() + 1))
    previous = scores.shift(1)
    # A one-week prediction requires a game last week. Keep that same sample
    # for longer windows, but don't count byes or missed games as zero points.
    actual = scores.where(previous.notna())
    # Rank using only information available before the target game, never its score.
    prior_averages = previous.expanding().mean() if limits else None
    errors = {
        weeks: (previous.rolling(weeks, min_periods=1).mean() - actual).abs()
        for weeks in range(1, len(scores))
    }

    results = []
    for slot in slots:
        ids = scores.columns.intersection(eligible_players(players, slot))
        sample = actual[ids].notna()
        if limits:
            sample &= starter_mask(prior_averages[ids], limits[slot])
        predictions = sample.sum().sum()
        best_weeks = best_error = None
        if predictions:
            mae = {
                weeks: round(error[ids].where(sample).sum().sum() / predictions, 10)
                for weeks, error in errors.items()
            }
            best_weeks = min(mae, key=mae.get)
            best_error = round(mae[best_weeks], 2)
        results.append({
            "Position": slot_label(slot),
            "Best lookback (weeks)": best_weeks,
            "Mean absolute error": best_error,
            "Predictions": predictions,
        })
    return pd.DataFrame(results, index=slots).convert_dtypes()


def best_lookbacks(results):
    if results.empty:
        return {}
    return results["Best lookback (weeks)"].dropna().astype(int).to_dict()


def position_rankings(history, players, owners, lookbacks, limit, limits=None):
    """Apply each slot's own lookback, optionally restricting its season-long starter pool."""
    end_week = max(history)
    if limits:
        averages = pd.DataFrame.from_dict(history, orient="index").mean().to_frame().T
    totals_by_window = {}
    rankings = {}
    for slot, weeks in lookbacks.items():
        if limits:
            eligible = averages.columns.intersection(eligible_players(players, slot))
            mask = starter_mask(averages[eligible], limits[slot]).iloc[0]
            pool = {pid: players[pid] for pid in mask.index[mask]}
        else:
            pool = players
        if limits or weeks not in totals_by_window:
            weekly = [history[week] for week in sorted(history) if week > end_week - weeks]
            totals_by_window[weeks] = season_totals(weekly, pool, owners)
        rankings[slot] = top_scorers(totals_by_window[weeks], slot, limit)
    return rankings


def highlight_matchups(rankings, roster, players, slot):
    eligible = eligible_players(players, slot)
    teams = {
        players[pid]["team"] for pid in roster_player_ids(roster)
        if pid in eligible and players[pid]["team"]
    }
    targets = {f"{prefix} {team}" for team in teams for prefix in ("vs", "@")}
    weeks = [column for column in rankings if column.startswith("Week ")]
    return rankings.style.map(
        lambda value: "background-color: #ffeb3b; color: #111111" if value in targets else "",
        subset=weeks,
    )


def points_allowed(schedule, weekly_matchups, players, slot):
    """Rank teams by opposing players' combined points per completed NFL game."""
    games = Counter()
    totals = defaultdict(Counter)
    matchups = defaultdict(dict)
    remaining = set()
    eligible = eligible_players(players, slot)

    for week, results in weekly_matchups.items():
        for pid, (opponent, score) in results.items():
            totals[week][opponent] += score if pid in eligible else 0

    allowed = Counter()
    scores = defaultdict(dict)
    for game in schedule:
        if game["status"] in CANCELED:
            continue
        week, home, away = game["week"], game["home"], game["away"]
        if game["status"] == "complete":
            for team in (home, away):
                if team not in totals[week]:
                    raise ValueError(f"Missing opponent stats for {team} in week {week}.")
                games[team] += 1
                allowed[team] += totals[week][team]
                scores[team][week] = round(totals[week][team], 2)
                matchups[team][week] = "Played"
        else:
            remaining.add(week)
            matchups[home][week] = f"vs {away}"
            matchups[away][week] = f"@ {home}"

    rows = []
    for team, weeks in sorted(matchups.items()):
        rows.append({
            "Team": team,
            "Allowed / game": round(allowed[team] / games[team], 8) if games[team] else None,
            "Games": games[team],
            **{f"Week {week}": weeks.get(week, "Bye") for week in sorted(remaining)},
            **scoring_trend([scores[team].get(week) for week in sorted(weekly_matchups)]),
        })
    if not rows:
        raise ValueError("No scheduled or completed games returned.")
    ranked = pd.DataFrame(rows).sort_values("Allowed / game", ascending=False, kind="stable")
    ranked.insert(0, "Rank", ranked["Allowed / game"].rank(ascending=False, method="min").astype("Int64"))
    return ranked
