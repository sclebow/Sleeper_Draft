## Top scorers at each of the league's starting roster positions over the last X weeks.

import requests
import streamlit as st

from league_config import DEFAULT_LEAGUE_ID
from season_analysis import (
    best_lookbacks,
    completed_weeks,
    position_rankings,
    prediction_windows,
    starter_limits,
)
from season_data import get_league, get_nfl_state, get_players, get_schedule, get_week_points
from trends import score_columns
from top_scorers import (
    current_nfl_week,
    player_owners,
    slot_label,
    starting_slots,
)

st.set_page_config(
    page_title="Top Scorers",
    layout="wide",
)


def show_prediction_windows(season, scoring_settings, players, slots, limits):
    st.subheader(f"Next-week prediction accuracy · {season}")
    st.caption(
        "The best lookback gives the lowest average error in fantasy points. We predict each "
        "player's next score from their average over the prior weeks, skipping byes and missed games. "
        "Early in the season, we use the history available so far. All lookbacks use the same "
        "players who played in consecutive weeks. Shorter lookbacks win ties."
    )
    try:
        weeks = completed_weeks(get_schedule(season))
        if len(weeks) < 2:
            st.info("Prediction accuracy needs at least two completed weeks.")
            return {}, {}
        with st.spinner("Comparing prediction windows..."):
            history = {}
            for week in weeks:
                history[week] = get_week_points(season, week, scoring_settings)
                if not history[week]:
                    raise ValueError(f"Sleeper has no stats for week {week} of {season}.")
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load prediction history: {error}")
        return {}, {}

    results = prediction_windows(history, players, slots, limits)
    lookbacks = best_lookbacks(results)
    if not lookbacks:
        st.info("No eligible players have played in consecutive weeks yet.")
    else:
        st.caption(f"Tested 1–{max(weeks) - 1} weeks using completed games through week {max(weeks)}.")
        st.dataframe(results, hide_index=True)
    return lookbacks, history


try:
    league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
    players = get_players()
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not load the league or players: {error}")
    st.stop()
season = league["season"]
scoring_settings = league["scoring_settings"]
slots = starting_slots(league["roster_positions"])

st.title("Top Scorers by Roster Position")
lookbacks = {}
limits = None
if st.toggle("Show best prediction window by position"):
    if st.checkbox(
        "Startable players only",
        help="Rank players by season points per game before each prediction. Keep as many as "
        "the league can start at that position, including ties. Flex pools also include the "
        "dedicated starters eligible there. The same filter applies to the rankings below.",
    ):
        limits = starter_limits(league["roster_positions"], len(rosters))
    lookbacks, history = show_prediction_windows(season, scoring_settings, players, slots, limits)

weeks_col, limit_col = st.columns(2)
if lookbacks:
    weeks_col.markdown("**Last X weeks**  \nAutomatic by position · completed weeks only")
    end_week = max(history)
else:
    try:
        current_week = current_nfl_week(league, get_nfl_state())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not determine the current week: {error}")
        st.stop()
    weeks_back = weeks_col.number_input(
        "Last X weeks",
        min_value=1,
        max_value=current_week,
        value=min(4, current_week),
        step=1,
        help=f"Between 1 and the current week ({current_week}).",
    )
    try:
        end_week = current_week if get_week_points(season, current_week, scoring_settings) else current_week - 1
        history = {}
        for week in range(max(1, end_week - weeks_back + 1), end_week + 1):
            history[week] = get_week_points(season, week, scoring_settings)
            if not history[week]:
                raise ValueError(f"No stats for week {week}.")
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load scoring history: {error}")
        st.stop()
    lookbacks = dict.fromkeys(slots, weeks_back)
    limits = None
    if end_week < current_week:
        st.caption(f"Week {current_week} has no stats yet.")
limit = limit_col.number_input("Players per position", min_value=1, max_value=50, value=10, step=1)

if end_week < 1:
    st.info(f"No {season} regular season games have been played yet.")
    st.stop()

rankings = position_rankings(history, players, player_owners(rosters, users), lookbacks, limit, limits)
st.caption(f"{season} regular season · League scoring · Includes free agents")
st.caption("Weekly points run oldest to newest. Last vs prior compares the last game with earlier games "
           "in the window, skipping missed weeks. Live scores may change.")

column_config = {
    "Total Pts": st.column_config.NumberColumn(format="%.2f"),
    "Pts/G": st.column_config.NumberColumn(format="%.2f"),
}

for slot in slots:
    st.subheader(slot_label(slot))
    if slot not in lookbacks:
        st.info("Not enough history to select a prediction window for this position.")
        continue
    weeks_back = lookbacks[slot]
    start_week = max(1, end_week - weeks_back + 1)
    st.caption(f"Week {end_week}" if start_week == end_week else f"Weeks {start_week}–{end_week}")
    if limits:
        st.caption(f"Starter range: top {limits[slot]} by season points per game, including ties.")
    weeks = [w for w in history if w >= start_week]
    st.dataframe(rankings[slot], hide_index=True, column_config={**column_config, **score_columns(weeks)})
