"""Season-long prediction accuracy and points allowed for Sleeper lineup slots."""

from collections import Counter, defaultdict

import pandas as pd

from top_scorers import eligible_players, slot_label


def completed_weeks(schedule):
    weeks = {game["week"] for game in schedule}
    unfinished = {game["week"] for game in schedule if game["status"] != "complete"}
    return sorted(weeks - unfinished)


def prediction_windows(weekly_points, players, slots):
    """Compare every lookback on the same player-weeks, using only earlier scores."""
    scores = pd.DataFrame.from_dict(weekly_points, orient="index").sort_index()
    if len(scores) < 2:
        return pd.DataFrame()

    scores = scores.reindex(range(1, scores.index.max() + 1))
    previous = scores.shift(1)
    # A one-week prediction requires a game last week. Keep that same sample
    # for longer windows, but don't count byes or missed games as zero points.
    actual = scores.where(previous.notna())
    counts = actual.count()
    errors = {}
    for weeks in range(1, len(scores)):
        forecast = previous.rolling(weeks, min_periods=1).mean()
        errors[weeks] = (forecast - actual).abs().sum()
    errors = pd.DataFrame(errors)

    results = []
    for slot in slots:
        ids = counts.index.intersection(eligible_players(players, slot))
        predictions = counts.loc[ids].sum()
        best_weeks = best_error = None
        if predictions:
            mae = (errors.loc[ids].sum() / predictions).round(10)
            best_weeks = mae.idxmin()
            best_error = round(mae.min(), 2)
        results.append({
            "Position": slot_label(slot),
            "Best lookback (weeks)": best_weeks,
            "Mean absolute error": best_error,
            "Predictions": predictions,
        })
    return pd.DataFrame(results).convert_dtypes()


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
    for game in schedule:
        week, home, away = game["week"], game["home"], game["away"]
        if game["status"] == "complete":
            for team in (home, away):
                if team not in totals[week]:
                    raise ValueError(f"Missing opponent stats for {team} in week {week}.")
                games[team] += 1
                allowed[team] += totals[week][team]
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
        })
    ranked = pd.DataFrame(rows).sort_values("Allowed / game", ascending=False, kind="stable")
    ranked.insert(0, "Rank", ranked["Allowed / game"].rank(ascending=False, method="min").astype("Int64"))
    return ranked
