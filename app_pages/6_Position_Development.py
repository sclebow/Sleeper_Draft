import requests
import streamlit as st

from dynasty import DEVELOPMENT_YEARS, position_development
from dynasty_data import get_draft_profiles, historical_seasons
from league_config import DEFAULT_LEAGUE_ID
from season_data import get_league, get_players


st.set_page_config(page_title="Position Development", layout="wide")
st.title("Position Development")
st.caption(
    "How long do NFL draft picks take to produce a fantasy starter season? "
    "Year 1 is the draft year, even if a player never enters a game."
)

try:
    league, rosters, _ = get_league(DEFAULT_LEAGUE_ID)
    if not rosters:
        raise ValueError("No league rosters returned. Cannot determine starting depth.")
    with st.spinner("Comparing draft classes with completed seasons..."):
        profiles = get_draft_profiles()
        history = historical_seasons(int(league["season"]), league["scoring_settings"])
        results = position_development(
            get_players(), league["roster_positions"], len(rosters), profiles, history
        )
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not load position development: {error}")
    st.stop()

if results.empty:
    st.info(f"No matched draft classes with {DEVELOPMENT_YEARS} complete seasons of data.")
    st.stop()

st.write(
    "**Year 2+ among breakouts** shows how often players who reached starter range needed "
    "more than one season to get there. Each Year column counts first-time breakouts. "
    "The median excludes players who never reached starter range."
)
st.dataframe(
    results.sort_values("Year 2+ among breakouts", ascending=False),
    hide_index=True,
    column_config={"Year 2+ among breakouts": st.column_config.NumberColumn(format="percent")},
)
st.caption("Completed seasons available: " + ", ".join(str(y) for y in sorted(history) if history[y]))
st.subheader("Cumulative breakout rate")
years = [f"Year {year}" for year in range(1, DEVELOPMENT_YEARS + 1)]
cohorts = results.set_index("Position")
rates = cohorts[years].cumsum(axis=1).div(cohorts["Drafted"], axis=0)
st.line_chart((100 * rates.T).round(1), x_label="Career year", y_label="Draft picks reaching starter range (%)")
st.caption("Share of all matched draft picks who reached starter range by each career year, including "
           "non-scorers in the denominator. Counts above show the size of each sample.")
st.write(
    f"Starter range means finishing among the top {len(rosters)} players in league-scored "
    "season totals per dedicated starting slot, including ties. Positions eligible only through "
    "flex use one slot per team. Each real position is evaluated separately."
)
st.caption(
    "We match NFL draft picks by Sleeper ID. A draft class is included at a position only if "
    f"that position had a positive scorer in each of the next {DEVELOPMENT_YEARS} seasons, starting with the draft year. "
    "**No breakout** counts everyone who fell short, even if they never scored. "
    "This measures fantasy production, not NFL starts. Sources: Sleeper and "
    "[DynastyProcess](https://github.com/dynastyprocess/data)."
)
