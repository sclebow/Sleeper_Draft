"""Current-week projections for rostered players and free agents."""

from collections import defaultdict
from statistics import mean

from scipy.optimize import linear_sum_assignment

from season_analysis import (
    best_lookbacks, depth_totals, points_allowed, prediction_windows, primary_position, starter_limits,
)
from top_scorers import eligible_positions, lineup_slots, on_nfl_roster, roster_player_ids, scoring_trend, slot_label

LOCKED_STATUSES = {"in_progress", "complete"}
UNAVAILABLE = {"Inactive", "Injured Reserve", "Suspended", "Sus", "Out", "IR", "PUP", "Doubtful", "NFI"}
DEPTH_NOTE = (
    "Role avg uses Sleeper's daily depth chart and positive fantasy points from completed weeks "
    "this season. Weekly scoring rank estimates past roles. When a starter returns, a QB2's "
    "relief production is scaled by the team's second-to-first QB scoring ratio. Games already "
    "spent behind the starter aren't discounted again. For shared roles, only games missed by "
    "teammates now ahead are adjusted. "
    "Unlisted players and positions without team history keep their average. For equally specific "
    "slots, the player's NFL position takes priority."
)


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


def is_available(player):
    return (
        on_nfl_roster(player)
        and player.get("status") not in UNAVAILABLE
        and player.get("injury") not in UNAVAILABLE
    )


def available_players(player_ids, players, games):
    for pid in player_ids:
        if pid not in players:
            continue
        player = players[pid]
        game = games.get(player["team"])
        if not game or game[1] not in ("pre_game", "scheduled"):
            continue
        if is_available(player):
            yield pid, game[0]


def active_depth_chart(players):
    """Group the full NFL directory by actual role, not fantasy eligibility or ownership."""
    groups = defaultdict(dict)
    for pid, player in players.items():
        team = player.get("team")
        order = player.get("depth_chart_order")
        if not team or not order or isinstance(order, bool) or not is_available(player):
            continue
        role = player.get("depth_chart_position")
        if not role and len(player["positions"]) == 1:
            role = player["positions"][0]
        if isinstance(order, str) and order.isdecimal():
            order = int(order)
        if not role or not isinstance(order, (int, float)) or order < 1 or order % 1 != 0:
            continue
        groups[team, role][pid] = int(order)

    chart = {}
    for (_, role), teammates in groups.items():
        for pid, order in teammates.items():
            ahead = [other for other, rank in teammates.items() if rank < order]
            chart[pid] = (role, order, ahead)
    return chart


def role_average(pid, chart, weeks, matchups, base, totals):
    """Estimate how much of the scoring average carries over to the current role."""
    if pid not in chart:
        return "Unlisted", base
    role, order, ahead = chart[pid]
    label = f"{role}{order}"
    if not ahead:
        if order > 1:
            label += " (first available)"
        return label, base
    if not totals:
        return label, base

    rank = 1 + len(ahead)
    production = totals.get(rank, 0)
    # Scale each game's production from the role then to the role now.
    adjusted = []
    for week in weeks:
        results = matchups[week]
        opponent, score = results[pid]
        # A QB or kicker can take over mid-game despite the starter recording stats.
        played = sum(
            other in results and results[other][0] == opponent
            and (role not in {"QB", "K", "PK"} or results[other][1] >= score)
            for other in ahead
        )
        previous = totals.get(1 + played, 0)
        adjusted.append(score * production / previous if score > 0 and previous and played < len(ahead) else score)
    return label, mean(adjusted)


def project_players(candidates, players, limits, schedule, week, matchups):
    history = {
        w: {pid: points for pid, (_, points) in results.items()}
        for w, results in matchups.items() if w < week
    }
    prior_games = [game for game in schedule if game["week"] in history]
    windows = best_lookbacks(prediction_windows(history, players, list(limits), limits))
    chart = active_depth_chart(players)
    team_totals = depth_totals(prior_games, matchups, players)
    factors = {}
    details = {}
    for pid, opponent in candidates:
        # Project a player once, even if the optimizer moves them into a flex slot.
        positions = set(players[pid]["positions"])
        eligible = [slot for slot in limits if not positions.isdisjoint(eligible_positions(slot))]
        if not eligible:
            continue
        player = players[pid]
        primary = primary_position(player)
        position = min(eligible, key=lambda slot: (
            len(eligible_positions(slot)), primary not in eligible_positions(slot), slot
        ))
        lookback = windows.get(position)
        weeks = [
            w for w, points in history.items()
            if pid in points and (not lookback or w >= week - lookback)
        ]
        if not weeks:
            lookback = None
            weeks = [w for w, points in history.items() if pid in points]
        if not weeks:
            continue

        if position not in factors:
            rankings = points_allowed(prior_games, matchups, players, position)
            factors[position] = matchup_factors(rankings)
        factor = factors[position].get(opponent, 1)
        base = mean(history[w][pid] for w in weeks)
        totals = team_totals.get((player["team"], primary))
        depth, adjusted = role_average(pid, chart, weeks, matchups, base, totals)
        details[pid] = {
            "NFL depth": depth,
            "Lookback": f"{lookback} wk" if lookback else "Season",
            "Avg pts": round(base, 2),
            "Role avg": round(adjusted, 2),
            "Matchup": f"{factor - 1:+.1%}",
            "Projected": round(adjusted + abs(adjusted) * (factor - 1), 2),
            **scoring_trend([history[w].get(pid) for w in sorted(history)]),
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
    owned = {pid for roster in rosters for pid in roster_player_ids(roster)}
    games = week_games(schedule, week)
    candidates = available_players(players.keys() - owned, players, games)
    limits = starter_limits(roster_positions, len(rosters))
    details = project_players(candidates, players, limits, schedule, week, matchups)
    ranked = sorted(details, key=lambda pid: (-details[pid]["Projected"], players[pid]["name"], pid))
    suggestions = {}
    for slot in limits:
        eligible = set(eligible_positions(slot))
        picks = [pid for pid in ranked if not eligible.isdisjoint(players[pid]["positions"])]
        suggestions[slot] = []
        for index, pid in enumerate(picks[:limit]):
            if not index or details[pid]["Projected"] != details[picks[index - 1]]["Projected"]:
                rank = index + 1
            suggestions[slot].append({"Rank": rank, **player_row(players[pid], games, details[pid])})
    return suggestions


def suggest_lineup(roster, players, roster_positions, team_count, schedule, week, matchups, starters):
    games = week_games(schedule, week)
    slots = lineup_slots(roster_positions)
    locked = locked_starters(starters, players, games)
    unavailable = set(roster.get("reserve") or []) | set(roster.get("taxi") or [])
    active = sorted(roster_player_ids(roster) - unavailable)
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
