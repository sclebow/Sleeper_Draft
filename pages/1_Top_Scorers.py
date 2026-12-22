## Top scorers at each of the league's starting roster positions over the last X weeks.

import streamlit as st

from league_config import DEFAULT_LEAGUE_ID
from top_scorers import (
    current_nfl_week,
    fetch_league,
    fetch_nfl_state,
    fetch_players,
    fetch_week_stats,
    player_owners,
    season_totals,
    slot_label,
    starting_slots,
    top_scorers,
    week_points,
)

st.set_page_config(
    page_title="Top Scorers",
    layout="wide",
)

CACHE_TTL = 3600  # 1 hour, so in-progress weeks stay reasonably fresh


@st.cache_data(ttl=CACHE_TTL)
def get_league(league_id):
    return fetch_league(league_id)


@st.cache_data(ttl=CACHE_TTL)
def get_nfl_state():
    return fetch_nfl_state()


@st.cache_data(ttl=86400)  # Sleeper asks that the full players list be fetched at most once per day
def get_players():
    return fetch_players()


@st.cache_data(ttl=CACHE_TTL)
def get_week_points(season, week, scoring_settings):
    return week_points(fetch_week_stats(season, week), scoring_settings)


league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
season = league["season"]
scoring_settings = league["scoring_settings"]
current_week = current_nfl_week(league, get_nfl_state())

st.title("Top Scorers by Roster Position")

weeks_col, limit_col = st.columns(2)
weeks_back = weeks_col.number_input(
    "Last X weeks",
    min_value=1,
    max_value=current_week,
    value=min(4, current_week),
    step=1,
    help=f"Between 1 and the current week ({current_week}).",
)
limit = limit_col.number_input("Players per position", min_value=1, max_value=50, value=10, step=1)

# End the window at the last week with stats, so a not-yet-played current week doesn't count as one of the X weeks.
end_week = current_week if get_week_points(season, current_week, scoring_settings) else current_week - 1
if end_week < 1:
    st.info(f"No {season} regular season games have been played yet.")
    st.stop()
start_week = max(1, end_week - weeks_back + 1)

with st.spinner("Loading player stats..."):
    weekly_points = [
        get_week_points(season, week, scoring_settings) for week in range(start_week, end_week + 1)
    ]
    totals = season_totals(weekly_points, get_players(), player_owners(rosters, users))

week_range = f"Week {end_week}" if start_week == end_week else f"Weeks {start_week}–{end_week}"
caption = (
    f"{week_range} of the {season} regular season, scored with the league's scoring settings. "
    "Includes free agents."
)
if end_week < current_week:
    caption += f" Week {current_week} has no stats yet."
st.caption(caption)

column_config = {
    "Total Pts": st.column_config.NumberColumn(format="%.2f"),
    "Pts/G": st.column_config.NumberColumn(format="%.2f"),
}

for slot in starting_slots(league["roster_positions"]):
    st.subheader(slot_label(slot))
    st.dataframe(top_scorers(totals, slot, limit), hide_index=True, column_config=column_config)
