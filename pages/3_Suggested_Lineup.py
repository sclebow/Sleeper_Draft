import requests
import streamlit as st

from league_config import DEFAULT_LEAGUE_ID
from lineup import LOCKED_STATUSES, suggest_lineup
from season_analysis import completed_weeks
from season_data import (
    get_league,
    get_matchup_points,
    get_matchups,
    get_nfl_state,
    get_players,
    get_schedule,
    select_roster,
)
from top_scorers import current_nfl_week, lineup_slots

st.set_page_config(page_title="Suggested Lineup", layout="wide")
st.title("Suggested Lineup")

try:
    league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
    roster = select_roster(rosters, users)
    if not roster:
        st.info("Select a fantasy team to see its lineup.")
        st.stop()
    season = league["season"]
    state = get_nfl_state()
    if state["season_type"] != "regular" or str(state["season"]) != str(season):
        st.info("Lineup suggestions are available during the league's NFL regular season.")
        st.stop()
    week = current_nfl_week(league, state)
    st.subheader(f"Week {week} · {season}")
    schedule = get_schedule(season)
    games = [game for game in schedule if game["week"] == week]
    if not games or all(game["status"] == "complete" for game in games):
        st.info("No games remain this week.")
        st.stop()
    weeks = [w for w in completed_weeks(schedule) if w < week]
    if not weeks:
        st.info("Lineup suggestions need at least one completed week of scoring.")
        st.stop()

    starters = []
    if any(game["status"] in LOCKED_STATUSES for game in games):
        starters = next((
            team.get("starters") for team in get_matchups(DEFAULT_LEAGUE_ID, week)
            if team["roster_id"] == roster["roster_id"]
        ), None)
        if not starters or len(starters) != len(lineup_slots(league["roster_positions"])):
            raise ValueError("Could not verify locked starters for this team.")

    with st.spinner("Comparing eligible lineups..."):
        matchups = {w: get_matchup_points(season, w, league["scoring_settings"]) for w in weeks}
        rows = suggest_lineup(
            roster, get_players(), league["roster_positions"], len(rosters),
            schedule, week, matchups, starters,
        )
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not suggest a lineup: {error}")
    st.stop()

st.caption(
    "Suggestions only. Players whose games have started stay locked. Bye weeks, reserve and taxi "
    "players, unavailable or doubtful players, and players without a scored game are excluded."
)
if any(row["Player"] == "Unfilled" for row in rows):
    st.warning("Some slots have no remaining eligible player with scoring history.")
st.dataframe(rows, hide_index=True)
st.metric("Projected points for unlocked starters", f"{sum(row.get('Projected', 0) for row in rows):.2f}")
st.caption(
    "Each player uses the best starter-range lookback for their most specific eligible position, "
    "or their season average if recent games are missing. The matchup adjustment uses half the "
    "opponent's percentage above or below average points allowed at that position. "
    "The lineup fills as many slots as possible, then maximizes projected points."
)
st.caption("Sleeper player and injury data refresh daily. Check late injury updates before setting your lineup.")
