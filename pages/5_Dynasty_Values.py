import requests
import streamlit as st

from dynasty import DRAFT_GAMES, HALF_VALUE_AGE, TIER_MINIMUMS, draft_profiles, dynasty_rankings
from league_config import DEFAULT_LEAGUE_ID
from season_analysis import completed_weeks
from season_data import (
    get_league,
    get_players,
    get_recent_matchup_points,
    get_schedule,
    get_week_points,
    roster_labels,
)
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


def scoring_history(season, scoring, live=False):
    schedule = get_schedule(season)
    weeks = set(completed_weeks(schedule))
    recent = set()
    if live:
        finals = {game["week"] for game in schedule if game["status"] == "complete"}
        if finals:
            recent = (finals - weeks) | {max(finals)}
    history = []
    for week in sorted(weeks | recent):
        if week in recent:
            # An opponent identifies the game even if the player has since changed teams.
            finished = {
                team for game in schedule if game["week"] == week and game["status"] == "complete"
                for team in (game["home"], game["away"])
            }
            try:
                results = get_recent_matchup_points(season, week, scoring)
            except (requests.RequestException, ValueError) as error:
                st.warning(f"Skipping {season} week {week} until Sleeper updates: {error}")
                continue
            scores = {pid: score for pid, (opponent, score) in results.items() if opponent in finished}
            if not scores:
                st.warning(f"Waiting for final stats for {season} week {week}.")
                continue
        else:
            scores = get_week_points(season, week, scoring)
            if not scores:
                raise ValueError(f"Missing weekly stats for week {week}.")
        history.append(scores)
    return history


@st.cache_data(ttl=86400, show_spinner=False)
def past_history(season, scoring):
    return scoring_history(season, scoring)


@st.fragment(run_every=60)
def show_rankings():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        season = int(league["season"])
        try:
            profiles = get_draft_profiles()
        except (requests.RequestException, ValueError) as error:
            st.warning(f"NFL draft data unavailable. No draft credit included: {error}")
            profiles = {}
        histories = []
        with st.spinner("Comparing player production and NFL draft capital..."):
            for year in (season, season - 1, season - 2):
                try:
                    if year == season:
                        scores = scoring_history(str(year), league["scoring_settings"], live=True)
                    else:
                        scores = past_history(str(year), league["scoring_settings"])
                except (requests.RequestException, ValueError) as error:
                    st.warning(f"Excluding {year} because scoring history is incomplete: {error}")
                    scores = []
                histories.append(scores)
        if not any(histories) and not profiles:
            raise ValueError("No scoring or draft history available.")
        rankings, trends = dynasty_rankings(
            get_players(), rosters, league["roster_positions"], profiles, *histories
        )
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load dynasty values: {error}")
        return

    st.caption(
        "Checks Sleeper every minute for final scores. Filters preserve overall ranks and tiers. "
        "Weeks with results: " + " · ".join(
            f"{season - lag}: {len(history)}" for lag, history in enumerate(histories)
        )
    )
    show_table(rankings, roster_labels(rosters, users))
    with st.expander("How dynasty value is estimated"):
        show_model(season, trends, len(rosters))


def show_table(rankings, labels):
    fantasy, nfl, status, tier = st.columns(4)
    roster = fantasy.selectbox(
        "Fantasy team", list(labels), index=None, format_func=labels.get, placeholder="All fantasy teams"
    )
    team = nfl.selectbox(
        "NFL team", sorted(rankings["NFL Team"].unique()), index=None, placeholder="All NFL teams"
    )
    ownership = status.selectbox("Fantasy status", ["All players", "Free agents", "Rostered"])
    tiers = tier.multiselect(
        "Dynasty tier", list(TIER_MINIMUMS), placeholder="All tiers",
        help="Minimum dynasty value per tier: " + " · ".join(
            f"{label}: {minimum}" for label, minimum in TIER_MINIMUMS.items()
        ),
    )
    if roster is not None:
        rankings = rankings[rankings["Roster"] == roster]
    if team is not None:
        rankings = rankings[rankings["NFL Team"] == team]
    if ownership != "All players":
        rankings = rankings[rankings["Roster"].isna() == (ownership == "Free agents")]
    if tiers:
        rankings = rankings[rankings["Tier"].isin(tiers)]

    if rankings.empty:
        st.info("No players match these filters.")
        return
    rankings["Fantasy Team"] = rankings.pop("Roster").map(labels).fillna("Free Agent")
    st.dataframe(
        rankings, hide_index=True,
        column_order=[
            "Rank", "Player", "Tier", "Dynasty value", "Pos", "Best pos", "NFL Team", "Fantasy Team",
            "Age", "NFL pick", "GP", "Weighted Pts/G", "Pos benchmark",
        ],
    )


def show_model(season, trends, team_count):
    st.write(
        "For each position, we replay past games in order and predict each player's next score "
        "from earlier games only. We choose the annual weight from 0% to 100% with the lowest "
        "mean absolute error. Each season back applies the weight again. Ties favor more history; "
        "without comparisons, all games count equally. Byes and missed games don't count."
    )
    st.dataframe([
        {
            "Position": position, str(season): "100%", str(season - 1): f"{rate:.0%}",
            str(season - 2): f"{rate**2:.2%}", "Next-game comparisons": samples,
        }
        for position, (rate, samples) in trends.items()
    ], hide_index=True)
    st.write(
        "This is a relative score, not a trade price. A score of 100 represents the production "
        "of a top player at the position before age and draft adjustments. Scores can exceed 100. "
        f"Each position's benchmark is the combined weighted points per game of its top {team_count} "
        "players by weighted total points. We compare players only with others at the same position, "
        "never with a flex pool. Best pos shows which position gives the highest value after age and "
        "draft adjustments. Weighted Pts/G and Pos benchmark use that position. GP counts each game once."
    )
    st.write(
        f"NFL draft capital counts as {DRAFT_GAMES} current-season games at 64 / (63 + overall pick) of the benchmark. "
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


show_rankings()
