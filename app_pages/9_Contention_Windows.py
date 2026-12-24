import pandas as pd
import requests
import streamlit as st

from dynasty import MIN_SEASON_GAMES
from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from league_history import load_capital
from outlook import PROJECTION_NOTE, contention
from season_data import get_league, get_players, roster_labels
from trends import show_lineup_history


st.set_page_config(page_title="Contention Windows", layout="wide")
st.title("Contention Windows")
st.caption(
    "When is each roster strongest? Compare projected starting lineups as today's players age "
    "and each team's draft picks turn into rookies."
)


@st.fragment(run_every=60)
def show_windows():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        _, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not project contention windows: {error}")
        return

    capital = load_capital(league, rosters, users, outlook)
    slots = league["roster_positions"]
    labels = roster_labels(rosters, users)
    show_lineup_history(league, labels)
    table, years, _ = contention(rosters, slots, outlook, capital)
    if not years:
        st.info("Not enough comparable history to project any future season.")
        return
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
    if len(years) > 1:
        compare = st.multiselect("Teams to compare", table["Team"].tolist(), placeholder="All teams")
        plotted = table[table["Team"].isin(compare)] if compare else table
        st.line_chart(plotted.set_index("Team")[seasons].T, x_label="Forecast season", y_label="Starting value")
    st.caption(
        "Includes IR and taxi squads. No future trades or waiver moves are assumed. "
        "Players without a projection add nothing."
    )

    if capital:
        st.subheader("How much do draft picks add to each lineup?")
        baseline, _, _ = contention(rosters, slots, outlook)
        impact = table[["Team"]].copy()
        for season in seasons:
            impact[season] = (table[season] - baseline.get(season, 0)).round(2)
        st.dataframe(impact, hide_index=True)
        st.caption(
            "Difference from keeping only today's players. Each round replays historical outcomes "
            "at their actual positions, starting in the draft year. Lineups are optimized for each "
            "replay and averaged. Original picks follow Sleeper transfers; unknown slots use the "
            "whole round, not an assumed draft order."
        )
        with st.expander("Pick ownership and historical returns"):
            st.write(capital.source)
            st.dataframe([{
                "Owner": labels[owner], "Pick (original team)": capital.picks[key].label(labels),
                **{str(year): round(value, 2) for year, value in capital.forecasts[key].items()},
            } for key, owner in capital.owners.items()], hide_index=True)
            st.caption("Individual pick values before lineup competition. Blank years have no projection.")
            st.dataframe(capital.evidence, hide_index=True)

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
