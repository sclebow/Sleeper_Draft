"""Shared draft cohorts and completed regular-season history for dynasty analysis."""

import requests
import streamlit as st

from dynasty import draft_profiles
from season_analysis import completed_weeks
from season_data import get_recent_matchup_points, get_schedule, get_week_points
from top_scorers import TIMEOUT


HISTORY_YEARS = 8


@st.cache_data(ttl=86400, show_spinner=False)
def get_draft_profiles():
    response = requests.get(
        "https://raw.githubusercontent.com/dynastyprocess/data/master/files/db_playerids.csv",
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return draft_profiles(response.content)


def scoring_history(season, scoring, live=False):
    schedule = get_schedule(season)
    if not live:
        schedule = [game for game in schedule if game["status"] not in {"canceled", "cancelled"}]
    weeks = set(completed_weeks(schedule))
    recent = set()
    if live:
        finals = {game["week"] for game in schedule if game["status"] == "complete"}
        if finals:
            recent = (finals - weeks) | {max(finals)}
    elif not weeks or any(game["status"] != "complete" for game in schedule):
        raise ValueError("Incomplete regular-season schedule.")
    history = []
    for week in sorted(weeks | recent):
        if week in recent:
            # An opponent identifies the game even if the player has since changed teams.
            finished = {
                team for game in schedule if game["week"] == week and game["status"] == "complete"
                for team in (game["home"], game["away"])
            }
            try:
                results = get_recent_matchup_points(season, week, scoring)
            except (requests.RequestException, ValueError) as error:
                st.warning(f"Skipping {season} week {week} until Sleeper updates: {error}")
                continue
            scores = {pid: score for pid, (opponent, score) in results.items() if opponent in finished}
            if not scores:
                st.warning(f"Waiting for final stats for {season} week {week}.")
                continue
        else:
            scores = get_week_points(season, week, scoring)
            if not scores:
                raise ValueError(f"Missing weekly stats for week {week}.")
        history.append(scores)
    return history


@st.cache_data(ttl=86400, show_spinner=False)
def past_history(season, scoring):
    return scoring_history(season, scoring)


def historical_seasons(season, scoring):
    history = {}
    for year in range(season - 1, season - HISTORY_YEARS - 1, -1):
        try:
            history[year] = past_history(str(year), scoring)
        except (requests.RequestException, ValueError) as error:
            st.warning(f"Excluding {year} because scoring history is incomplete: {error}")
            # Keep the calendar gap so comparisons and age estimates do not shift.
            history[year] = []
    return history
