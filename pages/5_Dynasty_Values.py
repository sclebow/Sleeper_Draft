import requests
import streamlit as st

from dynasty import DRAFT_GAMES, HALF_VALUE_AGE, draft_profiles, dynasty_rankings
from league_config import DEFAULT_LEAGUE_ID
from season_analysis import completed_weeks
from season_data import get_league, get_players, get_schedule, get_week_points, roster_labels
from top_scorers import TIMEOUT


st.set_page_config(page_title="Dynasty Values", layout="wide")
st.title("Dynasty Values")


@st.cache_data(ttl=86400, show_spinner=False)
def get_draft_profiles():
    response = requests.get(
        "https://raw.githubusercontent.com/dynastyprocess/data/master/files/db_playerids.csv",
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return draft_profiles(response.content)


def scoring_history(season, scoring):
    try:
        history = []
        for week in completed_weeks(get_schedule(season)):
            scores = get_week_points(season, week, scoring)
            if not scores:
                raise ValueError(f"Missing weekly stats for week {week}.")
            history.append(scores)
        return history
    except (requests.RequestException, ValueError) as error:
        st.warning(f"Excluding the {season} season because its scoring history is incomplete: {error}")
        return []


try:
    league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
    labels = roster_labels(rosters, users)
    season = str(league["season"])
    previous_season = str(int(season) - 1)
    with st.spinner("Comparing player production and NFL draft capital..."):
        try:
            profiles = get_draft_profiles()
        except (requests.RequestException, ValueError) as error:
            st.warning(f"NFL draft data unavailable. No draft credit included: {error}")
            profiles = {}
        current = scoring_history(season, league["scoring_settings"])
        previous = scoring_history(previous_season, league["scoring_settings"])
        if not current and not previous and not profiles:
            raise ValueError("No scoring or draft history available.")
        rankings = dynasty_rankings(
            get_players(), rosters, league["roster_positions"], profiles, current, previous
        )
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not load dynasty values: {error}")
    st.stop()

st.caption(
    f"League scoring · {season}: {len(current)} completed weeks · "
    f"{previous_season}: {len(previous)} completed weeks · Filters preserve overall ranks."
)
fantasy, nfl, status = st.columns(3)
roster = fantasy.selectbox(
    "Fantasy team", list(labels), index=None, format_func=labels.get, placeholder="All fantasy teams"
)
team = nfl.selectbox(
    "NFL team", sorted(rankings["NFL Team"].unique()), index=None, placeholder="All NFL teams"
)
ownership = status.selectbox("Fantasy status", ["All players", "Free agents", "Rostered"])
if roster is not None:
    rankings = rankings[rankings["Roster"] == roster]
if team is not None:
    rankings = rankings[rankings["NFL Team"] == team]
if ownership != "All players":
    rankings = rankings[rankings["Roster"].isna() == (ownership == "Free agents")]

if rankings.empty:
    st.info("No players match these filters.")
else:
    rankings["Fantasy Team"] = rankings.pop("Roster").map(labels).fillna("Free Agent")
    st.dataframe(
        rankings, hide_index=True,
        column_order=[
            "Rank", "Player", "Dynasty value", "Pos", "NFL Team", "Fantasy Team",
            "Age", "NFL pick", "GP", "Weighted Pts/G",
        ],
    )

with st.expander("How dynasty value is estimated"):
    st.write(
        "This is a relative score, not a trade price. A score of 100 represents the production "
        "of a top player at the position before age and draft adjustments. Scores can exceed 100. "
        f"Each position's benchmark is the combined points per game of its top {len(rosters)} "
        "players by weighted total points. Multi-position players use their first "
        "eligible position. Current-season games count twice as much as last season's; GP is unweighted."
    )
    st.write(
        f"NFL draft capital counts as {DRAFT_GAMES} games at 64 / (63 + overall pick) of the benchmark. "
        "That gives the first pick full credit and pick 65 half credit. Undrafted or unmatched "
        "players get no draft credit. Players without games can still earn value from draft capital."
    )
    st.write(
        "The age multiplier is 1 / (1 + 2^((age − midpoint) / 3)). The assumed half-value ages are "
        + ", ".join(f"{position} {age}" for position, age in HALF_VALUE_AGE.items())
        + ", and 31 for other positions. Unknown ages and team defenses have no age adjustment."
    )
    st.caption(
        "Sleeper supplies rosters, ages and game stats. [DynastyProcess](https://github.com/dynastyprocess/data) "
        "supplies overall NFL picks and missing ages, matched by Sleeper ID. Fantasy ownership includes IR and taxi squads."
    )
