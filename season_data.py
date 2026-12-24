"""Cached Sleeper data shared by the league analysis pages."""

import requests
import streamlit as st

from season_analysis import FINISHED, completed_weeks
from top_scorers import (
    TIMEOUT,
    current_nfl_week,
    fetch_league,
    fetch_matchups,
    fetch_nfl_state,
    fetch_players,
    fetch_week_stats,
    week_points,
)

SLEEPER = "https://api.sleeper.com"
CACHE_TTL = 3600


@st.cache_data(ttl=300)
def get_league(league_id):
    return fetch_league(league_id)


@st.cache_data(ttl=CACHE_TTL)
def get_nfl_state():
    return fetch_nfl_state()


@st.cache_data(ttl=60)
def get_matchups(league_id, week):
    return fetch_matchups(league_id, week)


def roster_labels(rosters, users):
    owners = {user["user_id"]: user for user in users}
    labels = {}
    for roster in rosters:
        owner = owners.get(roster.get("owner_id"), {})
        team = (owner.get("metadata") or {}).get("team_name")
        name = owner.get("display_name") or f"Roster {roster['roster_id']}"
        labels[roster["roster_id"]] = f"{team} ({name})" if team else name
    return labels


def select_roster(rosters, users, optional=False):
    labels = roster_labels(rosters, users)
    selected = st.selectbox(
        "Fantasy team",
        options=list(labels),
        format_func=labels.get,
        index=None if optional else 0,
        placeholder="Select a team to highlight matchups" if optional else "Select a team",
    )
    return next((roster for roster in rosters if roster["roster_id"] == selected), None)


@st.cache_data(ttl=86400)  # Sleeper requests at most one player directory download per day.
def get_players():
    return fetch_players()


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def get_week_points(season, week, scoring_settings):
    return week_points(fetch_week_stats(season, week), scoring_settings)


@st.cache_data(ttl=60)  # Kickoffs change which players can still be moved.
def get_schedule(season):
    response = requests.get(f"{SLEEPER}/schedule/nfl/regular/{season}", timeout=TIMEOUT)
    response.raise_for_status()
    games = response.json()
    if not isinstance(games, list) or not games or any(
        not {"week", "home", "away", "status"}.issubset(game) for game in games
    ):
        raise ValueError(f"Sleeper did not return a valid regular-season schedule for {season}.")
    return games


def projection_week(league):
    """Use the same current week and completed history on both suggestion pages."""
    season = league["season"]
    state = get_nfl_state()
    if state["season_type"] != "regular" or str(state["season"]) != str(season):
        st.info("Suggestions are available during the league's NFL regular season.")
        st.stop()
    week = current_nfl_week(league, state)
    st.subheader(f"Week {week} · {season}")
    schedule = get_schedule(season)
    games = [game for game in schedule if game["week"] == week]
    if not games or all(game["status"] in FINISHED for game in games):
        st.info("No games remain this week.")
        st.stop()
    weeks = [w for w in completed_weeks(schedule) if w < week]
    if not weeks:
        st.info("Suggestions need at least one completed week of scoring.")
        st.stop()
    return week, schedule, weeks


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def get_matchup_points(season, week, scoring_settings):
    return fetch_matchup_points(season, week, scoring_settings)


@st.cache_data(ttl=60, show_spinner=False)
def get_recent_matchup_points(season, week, scoring_settings):
    return fetch_matchup_points(season, week, scoring_settings)


def fetch_matchup_points(season, week, scoring_settings):
    # Unlike the v1 stat map, these rows identify the actual opponent at game time.
    response = requests.get(
        f"{SLEEPER}/stats/nfl/{season}/{week}",
        params={
            "season_type": "regular",
            "position[]": ["QB", "RB", "WR", "TE", "K", "DEF", "DL", "LB", "DB"],
            "order_by": "pts_ppr",
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Sleeper did not return weekly stats for week {week} of {season}.")
    stats = {row["player_id"]: row["stats"] for row in rows if row.get("stats")}
    points = week_points(stats, scoring_settings)
    matchups = {}
    for row in rows:
        pid = row["player_id"]
        if pid in points:
            if not row.get("opponent"):
                raise ValueError(f"Sleeper did not identify the opponent for player {pid} in week {week}.")
            matchups[pid] = (row["opponent"], points[pid])
    return matchups
