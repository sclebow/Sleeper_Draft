import requests
import streamlit as st

from league_config import DEFAULT_LEAGUE_ID
from lineup import DEPTH_NOTE, suggest_free_agents
from season_data import get_league, get_matchup_points, get_players, projection_week
from top_scorers import slot_label
from trends import score_columns

st.set_page_config(page_title="Free Agent Adds", layout="wide")
st.title("Free Agent Adds")

try:
    league, rosters, _ = get_league(DEFAULT_LEAGUE_ID)
    week, schedule, weeks = projection_week(league)
    limit = st.number_input("Adds per position", min_value=1, max_value=25, value=5, step=1)
    st.caption(
        "Ranked by projected points using your league's scoring, the best lookback for each "
        "player's position, and the opponent's points allowed. Season averages fill gaps in recent games."
    )
    st.caption(DEPTH_NOTE)
    st.caption(
        "Only unrostered players with scoring history and a game still to start are shown. "
        "Check waivers and late injury updates in Sleeper before making an add."
    )
    with st.spinner("Ranking free agents..."):
        matchups = {w: get_matchup_points(league["season"], w, league["scoring_settings"]) for w in weeks}
        suggestions = suggest_free_agents(
            rosters, get_players(), league["roster_positions"], schedule, week, matchups, limit
        )
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not suggest free agents: {error}")
    st.stop()

st.caption("Weekly points show actual scores in completed weeks, before depth or matchup adjustments.")
for slot, rows in suggestions.items():
    st.subheader(slot_label(slot))
    if rows:
        st.dataframe(rows, hide_index=True, column_config=score_columns(weeks))
    else:
        st.info("No eligible free agents with scoring history remain at this position.")
