"""Current-week projections for rostered players and free agents."""

from statistics import mean

from scipy.optimize import linear_sum_assignment

from season_analysis import best_lookbacks, points_allowed, prediction_windows, starter_limits
from top_scorers import eligible_positions, lineup_slots, slot_label

LOCKED_STATUSES = {"in_progress", "complete"}
UNAVAILABLE = {"Inactive", "Injured Reserve", "Suspended", "Out", "IR", "PUP", "Doubtful", "NFI"}


def optimal_starters(slots, players, projections):
    """Fill as many slots as possible, then maximize points without reusing anyone."""
    ids = list(projections)
    # Each slot also has an empty alternative. A full slot beats any points
    # difference, even if the only eligible player has a negative projection.
    bonus = 1 + sum(abs(score) for score in projections.values())
    weights = []
    for slot in slots:
        eligible = set(eligible_positions(slot))
        row = [
            -1 if eligible.isdisjoint(players[pid]["positions"]) else bonus + projections[pid]
            for pid in ids
        ]
        weights.append(row + [0] * len(slots))
    if not weights:
        return []
    _, columns = linear_sum_assignment(weights, maximize=True)
    return [ids[col] if col < len(ids) else None for col in columns]


def matchup_factors(rankings):
    """Move halfway from a neutral matchup to the opponent's allowance relative to league average."""
    played = rankings[rankings["Games"] > 0]
    if played.empty:
        return {}
    average = (played["Allowed / game"] * played["Games"]).sum() / played["Games"].sum()
    if average <= 0:
        return {}
    return {
        team: (1 + allowed / average) / 2
        for team, allowed in zip(played["Team"], played["Allowed / game"])
    }


def locked_starters(starters, players, games):
    locked = {}
    for index, pid in enumerate(starters):
        if not pid or pid == "0":
            continue
        if pid not in players:
            raise ValueError(f"Cannot check whether starter {pid} is locked.")
        game = games.get(players[pid]["team"])
        if game and game[1] in LOCKED_STATUSES:
            locked[index] = pid
    return locked


def week_games(schedule, week):
    games = {}
    for game in schedule:
        if game["week"] == week:
            home, away = game["home"], game["away"]
            games[home] = (away, game["status"])
            games[away] = (home, game["status"])
    return games


def available_players(player_ids, players, games):
    for pid in player_ids:
        if pid not in players:
            continue
        player = players[pid]
        game = games.get(player["team"])
        if not game or game[1] not in ("pre_game", "scheduled"):
            continue
        if player.get("active") is False or player.get("status") in UNAVAILABLE or player.get("injury") in UNAVAILABLE:
            continue
        yield pid, game[0]


def project_players(candidates, players, limits, schedule, week, matchups):
    history = {
        w: {pid: points for pid, (_, points) in results.items()}
        for w, results in matchups.items() if w < week
    }
    prior_games = [game for game in schedule if game["week"] in history]
    windows = best_lookbacks(prediction_windows(history, players, list(limits), limits))
    factors = {}
    details = {}
    for pid, opponent in candidates:
        # Project a player once, even if the optimizer moves them into a flex slot.
        positions = set(players[pid]["positions"])
        eligible = [slot for slot in limits if not positions.isdisjoint(eligible_positions(slot))]
        if not eligible:
            continue
        position = min(eligible, key=lambda slot: len(eligible_positions(slot)))
        lookback = windows.get(position)
        scores = [
            points[pid] for w, points in history.items()
            if pid in points and (not lookback or w >= week - lookback)
        ]
        if not scores:
            lookback = None
            scores = [points[pid] for points in history.values() if pid in points]
        if not scores:
            continue

        if position not in factors:
            rankings = points_allowed(prior_games, matchups, players, position)
            factors[position] = matchup_factors(rankings)
        factor = factors[position].get(opponent, 1)
        base = mean(scores)
        details[pid] = {
            "Lookback": f"{lookback} wk" if lookback else "Season",
            "Avg pts": round(base, 2),
            "Matchup": f"{factor - 1:+.1%}",
            "Projected": round(base + abs(base) * (factor - 1), 2),
        }
    return details


def player_row(player, games, projection, locked=False):
    return {
        "Player": player["name"],
        "Pos": "/".join(player["positions"]),
        "Team": player["team"],
        "Opponent": games[player["team"]][0],
        "Status": "Locked" if locked else player.get("injury") or "Available",
        **projection,
    }


def suggest_free_agents(rosters, players, roster_positions, schedule, week, matchups, limit):
    """Rank unrostered players once, then list them under every eligible league slot."""
    if not rosters:
        raise ValueError("Sleeper returned no league rosters. Cannot verify free agents.")
    owned = {
        pid for roster in rosters
        for group in ("players", "starters", "reserve", "taxi")
        for pid in roster.get(group) or []
    }
    games = week_games(schedule, week)
    candidates = available_players(players.keys() - owned, players, games)
    limits = starter_limits(roster_positions, len(rosters))
    details = project_players(candidates, players, limits, schedule, week, matchups)
    ranked = sorted(details, key=lambda pid: (-details[pid]["Projected"], players[pid]["name"], pid))
    suggestions = {}
    for slot in limits:
        eligible = set(eligible_positions(slot))
        picks = [pid for pid in ranked if not eligible.isdisjoint(players[pid]["positions"])]
        suggestions[slot] = [
            {"Rank": rank, **player_row(players[pid], games, details[pid])}
            for rank, pid in enumerate(picks[:limit], start=1)
        ]
    return suggestions


def suggest_lineup(roster, players, roster_positions, team_count, schedule, week, matchups, starters):
    games = week_games(schedule, week)
    slots = lineup_slots(roster_positions)
    locked = locked_starters(starters, players, games)
    unavailable = set(roster.get("reserve") or []) | set(roster.get("taxi") or [])
    active = (pid for pid in roster.get("players") or [] if pid not in unavailable)
    candidates = available_players(active, players, games)
    limits = starter_limits(roster_positions, team_count)
    details = project_players(candidates, players, limits, schedule, week, matchups)
    projections = {pid: player["Projected"] for pid, player in details.items()}

    open_slots = [slot for i, slot in enumerate(slots) if i not in locked]
    picks = iter(optimal_starters(open_slots, players, projections))
    rows = []
    for i, slot in enumerate(slots):
        pid = locked[i] if i in locked else next(picks)
        if pid is None:
            rows.append({"Slot": slot_label(slot), "Player": "Unfilled"})
            continue
        rows.append({
            "Slot": slot_label(slot),
            **player_row(players[pid], games, details.get(pid, {}), locked=i in locked),
        })
    return rows
