import pandas as pd
import requests
import streamlit as st

from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from league_history import league_seasons, load_drafts, load_trades
from picks import Capital, inventory
from returns import RETURN_NOTE, pick_results, trade_date, trade_report
from season_data import get_league, get_players, get_schedule, roster_labels


st.set_page_config(page_title="Trade History", layout="wide")
st.title("Trade History")
st.caption("See what each side gained or gave up, including the players selected with traded picks.")


@st.fragment(run_every=60)
def show_trades():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        seasons = league_seasons(league, rosters, users)
        index = st.selectbox("League season", range(len(seasons)), format_func=lambda i: seasons[i][0]["season"])
        past, teams, managers = seasons[index]
        labels = roster_labels(teams, managers)
        team = st.selectbox("Team", list(labels), index=None, format_func=labels.get, placeholder="All teams")
        with st.spinner("Loading completed trades..."):
            trades = load_trades(past["league_id"])
            if not trades:
                st.info("No completed trades for this season.")
                return
            _, outlook = load_insights(league, rosters, get_players())
            drafts, capital = [], None
            if any(trade.get("draft_picks") for trade in trades):
                drafts = load_drafts(seasons)
                rounds = (league.get("settings") or {}).get("draft_rounds")
                if rounds:
                    owners = inventory(league, rosters, drafts, [], outlook.targets)
                    capital = Capital(outlook, drafts, len(rosters), rounds, owners)
        try:
            schedule = get_schedule(str(past["season"]))
        except (requests.RequestException, ValueError) as error:
            st.warning(f"Using transaction weeks instead of schedule dates: {error}")
            schedule = []
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load trade history: {error}")
        return

    selected = pick_results(drafts)
    rows, details = [], {}
    for trade in trades:
        try:
            sides, assets = trade_report(trade, int(past["season"]), labels, outlook, selected, capital, schedule)
        except ValueError as error:
            st.warning(f"Skipping incomplete trade: {error}")
            continue
        if team is not None:
            sides = [side for side in sides if side["Roster"] == team]
        if not sides:
            continue
        date = trade_date(trade) or f"Week {trade['leg']}"
        number = len(details) + 1
        details[number] = (date, assets)
        rows.extend({"Trade": number, "Date": date, **side} for side in sides)
    if not rows:
        st.info("No trades for this team in the selected season.")
        return

    st.subheader("Net return by trade")
    st.dataframe(pd.DataFrame(rows).drop(columns="Roster").round(2), hide_index=True)
    st.caption(
        "Net = received minus sent. Only full weeks after the trade count. If dates are unavailable, "
        "the Sleeper transaction week is excluded. Net total is blank for unpriced assets such as FAAB "
        "or an unresolved pick. Other columns show known returns."
    )
    number = st.selectbox("Trade breakdown", list(details), format_func=lambda n: f"Trade {n} · {details[n][0]}")
    st.dataframe(pd.DataFrame(details[number][1]).drop(columns=["Sender", "Receiver"]).round(2), hide_index=True)
    st.caption(RETURN_NOTE)
    if capital and capital.evidence:
        with st.expander("How unspent picks are valued"):
            st.write(capital.source)
            st.dataframe(capital.evidence, hide_index=True)


show_trades()
