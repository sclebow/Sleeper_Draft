import requests
import streamlit as st

from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from league_history import completed_transactions, league_seasons
from season_data import get_league, get_players, get_schedule
from waivers import SOURCES, pickup_history, waiver_tables


st.set_page_config(page_title="Waiver History", layout="wide")
st.title("Waiver History")
st.caption("Which managers find the most value on waivers and in free agency? "
           "Compare pickup efficiency separately from total production and retained upside.")


def load_history(seasons, outlook):
    transactions, schedules = {}, {}
    for league, _, _ in seasons:
        year = int(league["season"])
        if year not in outlook.games and year != outlook.season:
            st.warning(f"Excluding {year}: no complete scoring history.")
            continue
        try:
            transactions[year] = completed_transactions(league["league_id"])
        except (requests.RequestException, ValueError) as error:
            st.warning(f"Excluding {year}: incomplete transactions. {error}")
            continue
        try:
            schedules[year] = get_schedule(str(year))
        except (requests.RequestException, ValueError) as error:
            st.warning(f"Using transaction weeks for {year}: {error}")
    return pickup_history(seasons, transactions, schedules, outlook)


@st.fragment(run_every=60)
def show_waivers():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        _, outlook = load_insights(league, rosters, get_players())
        with st.spinner("Following pickups through league renewals, drops and trades..."):
            seasons = league_seasons(league, rosters, users)
            names, pickups = load_history(seasons, outlook)
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load waiver history: {error}")
        return

    if not pickups:
        st.info("No completed waiver claims or free-agent signings found in the available seasons.")
        return
    source = st.selectbox("Acquisition type", ["All pickups", *SOURCES.values()])
    selected_source = None if source == "All pickups" else source
    paid = any(row["FAAB"] for row in pickups if not selected_source or row["Source"] == selected_source)
    adjust = st.toggle("Rank after FAAB spending", value=paid, disabled=not paid,
                       help="Subtract the first-season value the league earned per FAAB dollar spent.")
    board, annual, details = waiver_tables(names, pickups, outlook.games, selected_source, adjust)
    if details.empty:
        st.info("No pickups of this type in the available seasons.")
        return

    st.subheader("Acquisition leaderboard")
    if adjust:
        st.caption("Net value subtracts each winning bid multiplied by that season's league return per "
                   "FAAB dollar. Gross edge/add shows the comparison before spending.")
    elif not paid:
        st.info("No paid bids recorded. Ranking by production before FAAB.")
    if details["Bid"].ne("Known").any():
        st.warning("Some bids are missing or cover multiple players. Shared spending counts once. "
                   "These pickups count toward gross results but not FAAB-adjusted comparisons.")
    st.caption("Edge per add is acquisition-season value above or below other managers' pace that season, "
               "adjusted for weeks available. Higher is better. Check Compared before judging small samples.")
    config = {key: st.column_config.NumberColumn(format="percent") for key in ("Above peers", "Budget used")}
    st.dataframe(board.drop(columns="Manager"), hide_index=True, column_config=config)
    st.caption("Realized includes later seasons while held. Potential is separate and only for players still held. "
               "Projections never affect rank. FAAB totals include known winning bids, even for unrated pickups.")

    st.subheader("Who improved?")
    changes = board.dropna(subset=["Edge change"]).sort_values("Edge change", ascending=False)
    if changes.empty:
        st.info("Improvement needs two completed seasons with comparable pickups for the same manager.")
    else:
        improved = changes.loc[changes["Edge change"] > 0, "Team"].tolist()
        st.write("Improved: " + ", ".join(improved) if improved else "No manager improved over this period.")
        st.caption("Change in edge per add from each manager's earliest to latest comparable completed season "
                   "(From and To above). Positive means improved relative to peers, not necessarily above average.")
        st.bar_chart(changes, x="Team", y="Edge change", horizontal=True, sort=False)

    st.subheader("Season-by-season performance")
    managers = board.loc[board["Adds"] > 0, "Manager"].tolist()
    team = st.selectbox("Fantasy team", managers, format_func=names.get)
    history = annual[annual["Manager"] == team].sort_values("Season").copy()
    history["Season"] = history["Season"].astype(str)
    if history["Edge per add"].notna().any():
        st.bar_chart(history, x="Season", y="Edge per add", y_label="Value vs. peers per pickup")
    if outlook.remaining:
        st.caption(f"{outlook.season} is in progress. Its results count toward the leaderboard, not improvement.")
    st.dataframe(history.drop(columns=["Manager", "Team"]), hide_index=True, column_config=config)
    if history["Paid value/$"].notna().any():
        st.subheader("FAAB efficiency")
        st.bar_chart(history, x="Season", y=["Paid value/$", "League value/$"], stack=False,
                     y_label="First-season value per FAAB dollar")
        st.caption("Only rated, paid claims count toward value per dollar. Budget used compares recorded spending "
                   "with that season's starting budget, before any FAAB trades.")

    st.subheader("Individual pickups")
    year = st.selectbox("Acquisition season", history["Season"].tolist()[::-1], index=None, placeholder="All seasons")
    selected = details[details["Manager"] == team].drop(columns=["Manager", "Team"])
    if year:
        selected = selected[selected["Season"] == int(year)]
    st.dataframe(selected.sort_values("Realized", ascending=False), hide_index=True, column_order=[
        "Season", "Player", "Pos", "Source", "Added", "FAAB", "Bid", "First season", "Net value",
        "Edge", "Gross edge", "Points", "Realized", "Potential", "Status", "After week", "Weeks available",
    ])
    st.caption("Only full scoring weeks after the add and before a drop or trade count, including bench points. "
               "Weeks available includes weeks after an early cut so releasing a player cannot inflate efficiency.")

    with st.expander("How waiver value and improvement are measured"):
        st.write(
            "League value/$ divides first-season value from rated paid claims by their total winning bids. "
            "For adjusted comparisons we subtract the bid times that rate from each player's first-season "
            "value, then use net value for both the manager and peers. Zero bids and direct free-agent adds "
            "cost nothing. A small number of paid claims makes the rate less reliable."
        )
        st.write(
            "Each completed add counts once. A trade or drop ends its return; a later pickup starts a new record. "
            "We follow Sleeper owner IDs across team renames. Without an owner ID the roster is season-specific. "
            "Unverified exits receive no credit for the uncertain season. Missing years break ownership tracking."
        )
        st.write(
            "Under today's league scoring, 100 represents an average starter's full season at the player's "
            "best eligible position before today's waiver discount. We scale partial-season value by the share "
            "of scheduled games played. Potential sums available future projections, not trade proceeds."
        )
        st.write(
            "Rated adds have a positional benchmark and at least one completed week available. Non-scorers "
            "count as zero. Compared adds also have other managers' rated pickups in the same season and filter. "
            "Peer pace is their combined first-season value (net when adjusted) divided by their combined weeks available. "
            "Edge subtracts that pace times the pickup's available weeks from its first-season value. "
            "Above peers is the share of compared adds with positive edge."
        )
        st.caption("Transaction dates use the schedule when available; otherwise the transaction week is excluded. "
                   "Blank values mean insufficient data, not zero.")


show_waivers()
