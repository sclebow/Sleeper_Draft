import pandas as pd
import requests
import streamlit as st

from dynasty import MIN_SEASON_GAMES
from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from outlook import PROJECTION_NOTE, market
from season_data import get_league, get_players, roster_labels
from trends import season_columns, season_trends


st.set_page_config(page_title="Buy Low, Sell High", layout="wide")
st.title("Buy Low, Sell High")
st.caption(
    "Rostered players whose recent production is likely to change most next season, based on how "
    "past players with the same production, age and position fared."
)


@st.fragment(run_every=60)
def show_market():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        _, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not compare players: {error}")
        return

    table, year = market(outlook, rosters)
    labels = roster_labels(rosters, users)
    left, right = st.columns(2)
    mine = left.selectbox(
        "Your team", list(labels), index=None, format_func=labels.get, placeholder="All teams"
    )
    limit = right.number_input("Players per list", min_value=1, max_value=50, value=10, step=1)
    if table.empty:
        st.info("Not enough comparable history to project next season.")
    else:
        table = table.join(season_trends(outlook.data, table.index))
        config = season_columns(outlook.data)
        config["Chance to produce"] = st.column_config.NumberColumn(format="percent")
        table["Fantasy Team"] = table["Roster"].map(labels)
        columns = [column for column in table if column != "Roster"]
        sells = table if mine is None else table[table["Roster"] == mine]
        buys = table if mine is None else table[table["Roster"] != mine]
        st.subheader("Sell high")
        st.caption(f"Largest expected drops in value from recent production to {year}.")
        st.dataframe(sells[sells["Change"] < 0].nsmallest(limit, "Change")[columns],
                     hide_index=True, column_config=config)
        st.subheader("Buy low")
        st.caption(f"Largest expected gains in value from recent production to {year}.")
        st.dataframe(buys[buys["Change"] > 0].nlargest(limit, "Change")[columns],
                     hide_index=True, column_config=config)
        st.caption(
            "Recent share is production share in the base season: the latest settled season, "
            f"including an in-progress season once a player reaches {MIN_SEASON_GAMES} scoring games. "
            "Partial seasons compare against starters over the same weeks. Chance to produce is "
            f"the historical rate of {MIN_SEASON_GAMES}+ scoring games that season. Players who missed "
            "their latest settled season are excluded."
        )

    st.subheader("Has this worked historically?")
    rows = []
    annual = {}
    for pos in sorted(outlook.counts):
        result = outlook.backtest(pos, by_season=True)
        if result:
            samples, model, naive, results = result
            annual[pos] = pd.DataFrame(results)
            rows.append({
                "Position": pos, "Predictions": samples, "Projection error": round(model, 3),
                "No-change error": round(naive, 3), "Error reduction": 1 - model / naive if naive else None,
            })
    if rows:
        st.dataframe(
            rows, hide_index=True,
            column_config={"Error reduction": st.column_config.NumberColumn(format="percent")},
        )
        position = st.selectbox("Prediction history by position", list(annual))
        st.bar_chart(annual[position], x="Season", y=["Projection error", "No-change error"],
                     stack=False, y_label="Mean absolute error")
    else:
        st.info("Not enough seasons to test next-season projections yet.")
    st.caption(
        "Each past season is predicted using only seasons finished before it, then compared with "
        "assuming next season's production share equals this season's. Errors are mean absolute "
        "differences in production share."
    )
    with st.expander("How projections work"):
        st.write(PROJECTION_NOTE)


show_market()
