import requests
import streamlit as st

from league_config import DEFAULT_LEAGUE_ID
from season_analysis import FINISHED, highlight_matchups, points_allowed
from season_data import get_league, get_matchup_points, get_players, get_schedule, select_roster
from top_scorers import slot_label, starting_slots

st.set_page_config(page_title="Points Allowed", layout="wide")
st.title("Points Allowed by Position")

try:
    league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
    season = league["season"]
    roster = select_roster(rosters, users, optional=True)
    slot = st.selectbox("Roster position", starting_slots(league["roster_positions"]), format_func=slot_label)
    schedule = get_schedule(season)
    weeks = sorted({game["week"] for game in schedule if game["status"] == "complete"})
    with st.spinner("Loading completed games..."):
        weekly_matchups = {
            week: get_matchup_points(season, week, league["scoring_settings"]) for week in weeks
        }
        players = get_players()
        rankings = points_allowed(schedule, weekly_matchups, players, slot)
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not load points allowed: {error}")
    st.stop()

st.subheader(f"{slot_label(slot)} · {season} regular season")
st.caption(
    "Rank 1 allows the most fantasy points per game. Each game counts once, combining all "
    "eligible opposing players under your league's scoring rules. Only finished games count."
)
if not weeks:
    st.info("No games have finished yet. Rankings will appear after the first results.")
if any(game["status"] not in FINISHED for game in schedule):
    st.caption("Remaining opponents: vs = home, @ = away, from the ranked team's perspective.")
    if roster:
        st.caption("Yellow marks opponents with a player on your selected roster eligible at this position.")
        rankings = highlight_matchups(rankings, roster, players, slot)
else:
    st.info("No regular-season games remain.")

st.dataframe(
    rankings,
    hide_index=True,
    column_config={"Allowed / game": st.column_config.NumberColumn(format="%.2f")},
)
