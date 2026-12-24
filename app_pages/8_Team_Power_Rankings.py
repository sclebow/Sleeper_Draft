import requests
import streamlit as st

from dynasty_data import load_dynasty_data, load_dynasty_rankings
from league_config import DEFAULT_LEAGUE_ID
from outlook import power_rankings
from season_data import get_league, get_players, roster_labels
from top_scorers import lineup_slots, slot_label
from trends import show_lineup_history


st.set_page_config(page_title="Team Power Rankings", layout="wide")
st.title("Team Power Rankings")
st.caption(
    "Which rosters hold the most dynasty value where it counts: in the starting lineup. "
    "Values come straight from Dynasty Values."
)


@st.fragment(run_every=60)
def show_rankings():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        rankings, _, _ = load_dynasty_rankings(league, rosters, get_players(), load_dynasty_data(league))
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not rank teams: {error}")
        return

    slots = league["roster_positions"]
    labels = roster_labels(rosters, users)
    table, lineups = power_rankings(rosters, slots, rankings)
    order = table["Roster"].tolist()
    table.insert(1, "Team", table.pop("Roster").map(labels))
    st.dataframe(table, hide_index=True)
    st.caption(
        "Starting value: the most dynasty value a team can put in its lineup, filling every league "
        "starting slot. Each player counts once, at his best position's value. Bench value: everyone "
        "else, including fantasy IR and taxi squads. Position columns split starting value by each "
        "starter's best position. Starter age weights each starter's age by his dynasty value."
    )
    st.caption(
        "Players not on an NFL roster or not eligible for a league position have no dynasty value."
    )

    show_lineup_history(league, labels)
    st.subheader("Starting lineups")
    for roster_id in order:
        with st.expander(labels[roster_id]):
            rows = []
            for slot, pid in zip(lineup_slots(slots), lineups[roster_id]):
                if not pid:
                    rows.append({"Slot": slot_label(slot), "Player": "Unfilled"})
                    continue
                player = rankings.loc[pid]
                rows.append({
                    "Slot": slot_label(slot), "Player": player["Player"], "Pos": player["Pos"],
                    "Dynasty value": player["Dynasty value"], "Tier": player["Tier"], "Age": player["Age"],
                })
            st.dataframe(rows, hide_index=True)


show_rankings()
