import requests
import streamlit as st

from dynasty_data import load_dynasty_data, load_dynasty_rankings
from league_config import DEFAULT_LEAGUE_ID
from season_data import get_league, get_players
from top_scorers import eligible_players, slot_label, starting_slots
from trends import season_columns, season_trends


st.set_page_config(page_title="Dynasty Free Agent Adds", layout="wide")
st.title("Dynasty Free Agent Adds")
st.caption(
    "Unrostered players with positive dynasty value, ranked by long-term value rather than next week's "
    "projection. Injured players, rookies and players on bye can qualify. Fantasy IR and taxi squads count as owned."
)


@st.fragment(run_every=60)
def show_adds():
    limit = st.number_input("Adds per position", min_value=1, max_value=25, value=5, step=1)
    try:
        league, rosters, _ = get_league(DEFAULT_LEAGUE_ID)
        players = get_players()
        data = load_dynasty_data(league)
        rankings, _, _ = load_dynasty_rankings(league, rosters, players, data)
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load dynasty free agents: {error}")
        return

    free = rankings[rankings["Roster"].isna() & (rankings["Dynasty value"] > 0)].copy()
    if free.empty:
        st.info("No free agents have positive dynasty value.")
        return
    candidates = {pid: players[pid] for pid in free.index}
    free["Injury"] = free.index.map(lambda pid: candidates[pid].get("injury"))
    free = free.rename(columns={"Rank": "Overall rank"})
    free = free.join(season_trends(data, free.index))
    config = season_columns(data)
    st.caption(
        "Overall rank, tier and value match Dynasty Values. Players appear under every eligible slot "
        "using their best position's value. Check waiver availability in Sleeper."
    )
    for slot in starting_slots(league["roster_positions"]):
        st.subheader(slot_label(slot))
        adds = free[free.index.isin(eligible_players(candidates, slot))].head(limit)
        if adds.empty:
            st.info("No free agents with positive dynasty value at this position.")
            continue
        st.dataframe(
            adds[[
                "Player", "Dynasty value", "Tier", "Overall rank", "Pos", "Best pos", "NFL Team",
                "Season PPG", "PPG change", "Age", "NFL pick", "Injury", "GP", "Weighted Pts/G",
            ]],
            hide_index=True, column_config=config,
        )


show_adds()
