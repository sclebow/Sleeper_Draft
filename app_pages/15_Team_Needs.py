import requests
import streamlit as st

from dynasty import MIN_SEASON_GAMES
from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from league_history import load_capital
from needs import NEEDS_NOTE, Needs
from season_data import get_league, get_players, roster_labels
from top_scorers import roster_player_ids
from trends import show_lineup_history


st.set_page_config(page_title="Team Needs", layout="wide")
st.title("Team Needs")
st.caption("Where is the lineup thin now, and which positions will need reinforcements first?")


@st.fragment(run_every=60)
def show_needs():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        rankings, outlook = load_insights(league, rosters, get_players())
        capital = load_capital(league, rosters, users, outlook)
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not measure team needs: {error}")
        return
    labels = roster_labels(rosters, users)
    team = st.selectbox("Fantasy team", list(labels), format_func=labels.get)
    needs = Needs(rosters, league["roster_positions"], rankings, outlook, capital)
    st.subheader("Position gaps and projected coverage")
    st.caption("Larger gaps now indicate greater need. Year columns show the margin vs. league average: "
               "negative means below average, positive means above.")
    report = needs.report(team)
    st.dataframe(report, hide_index=True)
    years = [str(y) for y in needs.targets if y]
    if not report.empty and years and report[years].notna().any().any():
        margins = report.set_index("Position")[years].dropna(how="all")
        st.bar_chart(margins.T, stack=False, x_label="Forecast season", y_label="Margin vs. league average")
    st.caption(NEEDS_NOTE)
    show_lineup_history(league, labels, team)

    st.subheader("How long could each player contribute?")
    roster = next(r for r in rosters if r["roster_id"] == team)
    rows = []
    for pid in sorted(roster_player_ids(roster)):
        if pid not in rankings.index:
            continue
        projection = needs.projections[pid]
        chances = [p.chance for p in projection.values() if p.chance is not None]
        player = rankings.loc[pid]
        rows.append({
            "Player": player["Player"], "Position": player["Pos"], "Age": player["Age"],
            "Dynasty value": player["Dynasty value"],
            "Expected producing seasons": round(sum(chances), 2) if chances else None,
            "Years rated": len(chances),
            **{str(y): round(p.value, 2) for y, p in projection.items()},
        })
    if rows:
        st.dataframe(sorted(rows, key=lambda row: -row["Dynasty value"]), hide_index=True)
    else:
        st.info("No league-eligible players on this roster have dynasty values.")
    st.caption(
        f"Year columns show player value. Expected producing seasons sums the historical probabilities "
        f"of {MIN_SEASON_GAMES}+ scoring games in each rated season. A blank means insufficient history."
    )


show_needs()
