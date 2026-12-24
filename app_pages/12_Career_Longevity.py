import requests
import streamlit as st

from dynasty import MIN_SEASON_GAMES
from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from outlook import PROJECTION_NOTE
from season_data import get_league, get_players, roster_labels
from top_scorers import roster_player_ids


st.set_page_config(page_title="Career Longevity", layout="wide")
st.title("Career Longevity")
st.caption(
    "How long do players keep producing at each position and age? Historical rates, and what they "
    "mean for rostered players."
)


@st.fragment(run_every=60)
def show_longevity():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        _, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load career history: {error}")
        return

    st.subheader("Historical rates by age")
    pos = st.selectbox("Position", sorted(outlook.counts))
    rates = outlook.retention(pos)
    if rates.empty:
        st.info("No consecutive completed seasons with known ages at this position.")
    else:
        if len(rates) > 1:
            st.line_chart((100 * rates.set_index("Age")[["Produced again", "Starter range next season"]]).round(1),
                          x_label="Age", y_label="Next-season rate (%)")
        st.dataframe(
            rates, hide_index=True,
            column_config={
                column: st.column_config.NumberColumn(format="percent")
                for column in ("Produced again", "Starter range next season")
            },
        )
    st.caption(
        f"Each row covers players with {MIN_SEASON_GAMES}+ scoring games in a completed season at that "
        f"age. Produced again: {MIN_SEASON_GAMES}+ scoring games the next season. Starter range: "
        f"among the top {outlook.counts[pos]} by league-scored season total, including ties. "
        "Small samples vary a lot."
    )
    annual = outlook.retention(pos, by_season=True)
    if len(annual) > 1:
        st.subheader(f"{pos} retention by season")
        st.line_chart((100 * annual.set_index("Season")[["Produced again", "Starter range next season"]]).round(1),
                      x_label="Base season", y_label="Next-season rate (%)")
        st.caption("Includes all ages, even when unknown. Each season is compared only to the following season.")

    st.subheader(f"Rostered players eligible at {pos}")
    labels = roster_labels(rosters, users)
    team = st.selectbox("Fantasy team", list(labels), index=None, format_func=labels.get, placeholder="All teams")
    selected = [roster for roster in rosters if team is None or roster["roster_id"] == team]
    rows = []
    for roster in selected:
        for pid in roster_player_ids(roster):
            if pos not in outlook.positions.get(pid, ()):
                continue
            projection = outlook.project(pid)
            if not projection:
                continue
            chances = {str(year): result.chance for year, result in projection.items()}
            known = [chance for chance in chances.values() if chance is not None]
            rows.append({
                "Player": outlook.names[pid], "Pos": "/".join(outlook.positions[pid]),
                "Fantasy Team": labels[roster["roster_id"]], "Age": outlook.ages.get(pid),
                **chances,
                "Expected producing seasons": round(sum(known), 2) if known else None,
                "Seasons projected": len(known),
            })
    if not rows:
        st.info("No rostered players have enough comparable history to project.")
    else:
        rows.sort(key=lambda row: (row["Expected producing seasons"] is None, -(row["Expected producing seasons"] or 0)))
        years = [str(year) for year in outlook.targets]
        st.dataframe(
            rows, hide_index=True,
            column_config={year: st.column_config.NumberColumn(format="percent") for year in years},
        )
    st.caption(
        f"Each season shows the historical chance of {MIN_SEASON_GAMES}+ scoring games that season "
        "for past players with the same position, production and age, or the same draft capital "
        "and seasons since the draft. Expected producing seasons adds those chances. Players "
        "without enough comparable history aren't shown."
    )
    with st.expander("How projections work"):
        st.write(PROJECTION_NOTE)


show_longevity()
