import pandas as pd
import requests
import streamlit as st

from dynasty import MIN_SEASON_GAMES
from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from outlook import PROJECTION_NOTE, contention
from season_data import get_league, get_players, roster_labels


st.set_page_config(page_title="Contention Windows", layout="wide")
st.title("Contention Windows")
st.caption(
    "When is each roster strongest? Each team's best projected starting lineup for the next "
    "seasons, assuming no roster moves."
)


@st.fragment(run_every=60)
def show_windows():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        _, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not project contention windows: {error}")
        return

    table, years, _ = contention(rosters, league["roster_positions"], outlook)
    if not years:
        st.info("Not enough comparable history to project any future season.")
        return
    labels = roster_labels(rosters, users)
    seasons = [str(year) for year in years]
    table.insert(0, "Team", table.pop("Roster").map(labels))
    ranks = table[seasons].rank(method="min", ascending=False).astype(int)
    table["Peak season"] = table[seasons].idxmax(axis=1)
    table["Best rank"] = ranks.min(axis=1)
    table = table.sort_values(seasons[0], ascending=False, kind="stable")

    st.subheader("Projected starting lineup value")
    st.dataframe(table, hide_index=True)
    st.subheader("League rank by season")
    st.dataframe(pd.concat([table[["Team"]], ranks.loc[table.index]], axis=1), hide_index=True)
    st.line_chart(table.set_index("Team")[seasons].T)
    st.caption(
        "Each season re-picks the best lineup from today's roster, including fantasy IR and taxi "
        "squads, so it shows how today's roster ages and holds up. It doesn't account for draft "
        "picks, waiver adds or trades. Players without a projection add nothing."
    )

    with st.expander("How projections work"):
        st.write(PROJECTION_NOTE)
        st.write(
            f"Historical examples behind projections for players coming off a {MIN_SEASON_GAMES}+ game season:"
        )
        st.dataframe(outlook.evidence("veteran"), hide_index=True)
        st.write("Historical draft-class examples behind projections for players without one:")
        st.dataframe(outlook.evidence("rookie"), hide_index=True)
        st.caption("Year 1 is the draft year. A blank cell means too few examples to project.")


show_windows()
