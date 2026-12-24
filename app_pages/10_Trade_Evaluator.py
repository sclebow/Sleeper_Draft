import requests
import streamlit as st

from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from outlook import PROJECTION_NOTE, evaluate_trade
from season_data import get_league, get_players, roster_labels
from top_scorers import roster_player_ids


st.set_page_config(page_title="Trade Evaluator", layout="wide")
st.title("Trade Evaluator")
st.caption(
    "How a trade changes each team's best starting lineup, now by dynasty value and in each "
    "projected season. Players only add value if they would start."
)


@st.fragment(run_every=60)
def show_trade():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        rankings, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load trade values: {error}")
        return
    if len(rosters) < 2:
        st.info("Trades need at least two league rosters.")
        return

    labels = roster_labels(rosters, users)
    owned = {roster["roster_id"]: roster_player_ids(roster) for roster in rosters}
    left, right = st.columns(2)
    first = left.selectbox("Team A", list(labels), format_func=labels.get)
    second = right.selectbox("Team B", [rid for rid in labels if rid != first], format_func=labels.get)

    def options(roster_id):
        # Only players with a dynasty value can change a lineup; list the most valuable first.
        return rankings[rankings.index.isin(owned[roster_id])].index.tolist()

    def describe(pid):
        player = rankings.loc[pid]
        return f"{player['Player']} ({player['Pos']}, {player['Dynasty value']:.1f})"

    # Keys keep selections through the minute refresh, when values and their order can change.
    gives = left.multiselect(f"{labels[first]} sends", options(first), format_func=describe, key=f"sends_{first}")
    gets = right.multiselect(f"{labels[second]} sends", options(second), format_func=describe, key=f"sends_{second}")
    if not gives and not gets:
        st.info("Select players to compare.")
        return

    results, projections = evaluate_trade(
        rosters, league["roster_positions"], rankings, outlook, first, second, gives, gets
    )
    for column, team in ((left, first), (right, second)):
        column.subheader(labels[team])
        table = results[results["Roster"] == team].drop(columns="Roster")
        column.dataframe(table, hide_index=True)
        now = table.iloc[0]["Change"]
        future = table.iloc[1:]["Change"]
        column.metric("Starting value now", f"{table.iloc[0]['After']:.2f}", f"{now:+.2f}")
        if len(future):
            column.metric(
                "Projected seasons improved", f"{(future > 0).sum()} of {len(future)}",
                f"{future.sum():+.2f} total",
            )

    rows = []
    for pid in [*gives, *gets]:
        player = rankings.loc[pid]
        row = {
            "Player": player["Player"], "To": labels[second] if pid in gives else labels[first],
            "Pos": player["Pos"], "Age": player["Age"], "Dynasty value": player["Dynasty value"],
        }
        for year, projection in projections[pid].items():
            row[str(year)] = round(projection.value, 2)
        rows.append(row)
    st.subheader("Players moving")
    st.dataframe(rows, hide_index=True)
    st.caption(
        "Now uses each player's dynasty value. Future columns use projected value. Lineups are "
        "re-picked after the trade, including fantasy IR and taxi squads. Roster limits, draft "
        "picks and future moves aren't included."
    )
    with st.expander("How projections work"):
        st.write(PROJECTION_NOTE)


show_trade()
