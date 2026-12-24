## Helpers for ranking the top fantasy scorers at each of a Sleeper league's starting roster slots.
## Points are computed like Sleeper does: each weekly stat multiplied by the league's scoring setting for it.

from decimal import Decimal
from statistics import mean

import pandas as pd
import requests
import truststore

truststore.inject_into_ssl()

SLEEPER_API = "https://api.sleeper.app/v1"
TIMEOUT = 30
LAST_REGULAR_SEASON_WEEK = 18

NON_STARTING_SLOTS = {"BN", "IR", "TAXI"}

# Sleeper flex slot codes -> (display label, eligible player positions)
FLEX_SLOTS = {
    "FLEX": ("Flex", ("RB", "WR", "TE")),
    "WRRB_FLEX": ("RB/WR Flex", ("RB", "WR")),
    "REC_FLEX": ("WR/TE Flex", ("WR", "TE")),
    "SUPER_FLEX": ("Superflex", ("QB", "RB", "WR", "TE")),
    "IDP_FLEX": ("IDP Flex", ("DL", "LB", "DB")),
}

TOTALS_COLUMNS = ["Player", "Pos", "NFL Team", "Fantasy Team", "Total Pts", "GP", "Pts/G",
                  "Scores", "Last vs prior", "positions"]


def _get_json(path):
    response = requests.get(f"{SLEEPER_API}/{path}", timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


def fetch_league(league_id):
    return (
        _get_json(f"league/{league_id}"),
        _get_json(f"league/{league_id}/rosters"),
        _get_json(f"league/{league_id}/users"),
    )


def fetch_nfl_state():
    return _get_json("state/nfl")


def fetch_players():
    """Return NFL player and team-defense details keyed by Sleeper ID."""
    players = {}
    for player_id, player in _get_json("players/nfl").items():
        positions = player.get("fantasy_positions") or [player.get("position")]
        name = player.get("full_name") or f"{player.get('first_name') or ''} {player.get('last_name') or ''}".strip()
        players[player_id] = {
            "name": name or player_id,
            "positions": [position for position in positions if position],
            "team": player.get("team") or "",
            "age": player.get("age"),
            "status": player.get("status"),
            "injury": player.get("injury_status"),
            "active": player.get("active"),
            "depth_chart_position": player.get("depth_chart_position") or player.get("position"),
            "depth_chart_order": player.get("depth_chart_order"),
        }
    return players


def fetch_week_stats(season, week):
    return _get_json(f"stats/nfl/regular/{season}/{week}") or {}


def fetch_matchups(league_id, week):
    return _get_json(f"league/{league_id}/matchups/{week}")


def fetch_records(path):
    records = _get_json(path)
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError(f"Sleeper did not return a list of records for {path}.")
    return records


def current_nfl_week(league, nfl_state):
    """The current regular-season week for the league's season, else the league's last scored week."""
    if str(nfl_state.get("season")) == str(league["season"]) and nfl_state.get("season_type") == "regular":
        week = nfl_state.get("week")
    else:
        week = league.get("settings", {}).get("last_scored_leg")
    return max(1, min(int(week or 1), LAST_REGULAR_SEASON_WEEK))


def starting_slots(roster_positions):
    """Unique starting slots in league order, e.g. ['QB', 'RB', 'WR', 'TE', 'FLEX', 'SUPER_FLEX', 'DL', ...]."""
    return list(dict.fromkeys(lineup_slots(roster_positions)))


def lineup_slots(roster_positions):
    return [slot for slot in roster_positions if slot not in NON_STARTING_SLOTS]


def eligible_positions(slot):
    return FLEX_SLOTS[slot][1] if slot in FLEX_SLOTS else (slot,)


def eligible_players(players, slot):
    eligible = set(eligible_positions(slot))
    return {pid for pid, player in players.items() if not eligible.isdisjoint(player["positions"])}


def on_nfl_roster(player):
    team = (player.get("team") or "").strip().upper()
    status = (player.get("status") or "").lower().replace(" ", "")
    return (
        team not in {"", "FA", "FREE AGENT", "N/A", "NONE", "UNK"}
        and player.get("active") is not False
        and status not in {
            "retired", "reserve/retired", "inactive", "freeagent", "fa", "unsigned",
            "released", "cut", "waived", "practicesquad",
        }
    )


def slot_label(slot):
    if slot in FLEX_SLOTS:
        label, positions = FLEX_SLOTS[slot]
        return f"{label} ({'/'.join(positions)})"
    return slot


def score_stats(stats, scoring_settings):
    # Round once per player-week, without binary float error at half-cent boundaries.
    points = sum(
        Decimal(str(value)) * Decimal(str(scoring_settings[stat]))
        for stat, value in stats.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value and scoring_settings.get(stat)
    )
    return float(round(points, 2))


def week_points(stats, scoring_settings):
    """League-scored points for every player who played in one week of raw Sleeper stats."""
    points = {}
    for player_id, player_stats in stats.items():
        score = score_stats(player_stats, scoring_settings)
        if score or (player_stats.get("gp") or 0) > 0:
            points[player_id] = score
    return points


def roster_player_ids(roster):
    return {
        pid for group in ("players", "starters", "reserve", "taxi")
        for pid in roster.get(group) or [] if pid and pid != "0"
    }


def player_owners(rosters, users):
    """{player_id: owner display name} for every player on a league roster."""
    names = {user["user_id"]: user["display_name"] for user in users}
    return {
        player_id: names.get(roster.get("owner_id"), f"Roster {roster['roster_id']}")
        for roster in rosters
        for player_id in roster_player_ids(roster)
    }


def scoring_trend(scores):
    """Compare the latest observed result with earlier appearances, not missed games."""
    played = [score for score in scores if score is not None]
    return {
        "Scores": scores,
        "Last vs prior": round(played[-1] - mean(played[:-1]), 2) if len(played) > 1 else None,
    }


def season_totals(weekly_points, players, owners):
    """Total points, games played and points per game for each player across the given weeks."""
    weekly_points = list(weekly_points)
    totals = {}
    for points_by_player in weekly_points:
        for player_id, points in points_by_player.items():
            total, games = totals.get(player_id, (0, 0))
            totals[player_id] = (total + round(points * 100), games + 1)

    rows = []
    for player_id, (cents, games) in totals.items():
        player = players.get(player_id)
        if not player:
            continue
        rows.append({
            "Player": player["name"],
            "Pos": "/".join(player["positions"]),
            "NFL Team": player["team"],
            "Fantasy Team": owners.get(player_id, "Free Agent"),
            "Total Pts": cents / 100,
            "GP": games,
            "Pts/G": round(cents / games) / 100,
            **scoring_trend([week.get(player_id) for week in weekly_points]),
            "positions": player["positions"],
        })
    return pd.DataFrame(rows, columns=TOTALS_COLUMNS)


def top_scorers(totals, slot, limit):
    """The `limit` highest-scoring players eligible for a roster slot, ranked by total points."""
    eligible = set(eligible_positions(slot))
    is_eligible = totals["positions"].map(lambda positions: not eligible.isdisjoint(positions)).astype(bool)
    ranked = (
        totals[is_eligible]
        .sort_values(["Total Pts", "Pts/G", "Player"], ascending=[False, False, True])
        .head(limit)
        .drop(columns="positions")
        .reset_index(drop=True)
    )
    ranked.insert(0, "Rank", ranked["Total Pts"].rank(method="min", ascending=False).astype(int))
    return ranked
