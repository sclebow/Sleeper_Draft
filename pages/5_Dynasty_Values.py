import requests
import streamlit as st

from dynasty import (
    AGE_HORIZON,
    DRAFT_GAMES,
    MIN_AGE_SAMPLES,
    MIN_SEASON_GAMES,
    TIER_MINIMUMS,
    draft_profiles,
    dynasty_rankings,
)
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
        rankings, trends, aging = dynasty_rankings(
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
    with st.expander("Which positions are easiest to replace?"):
        show_waivers(aging, len(rosters))
    with st.expander("How dynasty value is estimated"):
        show_model(season, trends, aging, len(rosters))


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
        column_config={
            "Waiver discount": st.column_config.NumberColumn(
                format="percent", help="Share of value removed because of available replacements at Best pos."
            ),
        },
        column_order=[
            "Rank", "Player", "Tier", "Dynasty value", "Pos", "Best pos", "Waiver discount",
            "NFL Team", "Fantasy Team", "Age", "Age factor", "NFL pick", "GP", "Weighted Pts/G", "Pos benchmark",
        ],
    )


def percent(value):
    return "—" if value is None else f"{min(max(value, 0), 1):.0%}"


def show_waivers(models, team_count):
    st.write(
        "A larger discount means more of a player's value is available for free. We use today's "
        "unrostered, available players on NFL teams, not historical ownership. IR and taxi players count as owned."
    )
    st.dataframe([
        {
            "Position": pos, "Waiver discount": percent(model["discount"]),
            "Free-agent depth": percent(model["replacement"]),
            "Top-5 FA weeks": percent(model["top_five_rate"]),
            "Weekly FA level": percent(model["weekly_level"]),
        }
        for pos, model in sorted(models.items(), key=lambda item: -item[1]["discount"])
    ], hide_index=True)
    st.write(
        f"Free-agent depth compares the top {team_count} available players with the top {team_count} "
        "overall at their position by weighted total points. We average the ratios rank by rank, "
        "counting missing replacements as zero."
    )
    st.write(
        "Top-5 FA weeks shows how often a current free agent finished in the top five, including ties. "
        "Weekly FA level averages the best such score divided by the leader's score, or zero if none "
        "made the top five. We use each position's season weights and skip weeks with fewer than five "
        "positive scorers. A dash means no qualifying data and no discount from that measure."
    )
    st.caption(
        "Value kept = (1 − free-agent depth) × (1 − weekly FA level). "
        "For example, 80% depth and a 75% weekly level leave 5% of the original value."
    )


def describe_peak(model):
    if model["ages"] is None:
        return f"Fewer than {MIN_AGE_SAMPLES} comparisons"
    low, high = model["ages"]
    if model["peak"] is None:
        return "No decline found"
    if model["peak"] < low:
        return f"Before {low:g}"
    return f"After {high:g}" if model["peak"] > high else f"{model['peak']:.1f}"


def show_model(season, trends, aging, team_count):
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
        "of a top player at the position before age, draft and waiver adjustments. Scores can exceed 100. "
        f"Each position's benchmark is the combined weighted points per game of its top {team_count} "
        "players by weighted total points. We compare players only with others at the same position, "
        "never with a flex pool. Best pos shows which position gives the highest value after all "
        "adjustments. Weighted Pts/G and Pos benchmark use that position. GP counts each game once."
    )
    st.write(
        f"NFL draft capital counts as {DRAFT_GAMES} current-season games at 64 / (63 + overall pick) of the benchmark. "
        "That gives the first pick full credit and pick 65 half credit. Undrafted or unmatched "
        "players get no draft credit. Players without games can still earn value from draft capital."
    )
    st.write(
        f"Age effects come from players with at least {MIN_SEASON_GAMES} games in consecutive seasons. "
        "For each position, we fit next-season points per game from current points per game and age, "
        "weighted by games played. Holding current production fixed separates aging from "
        "regression to the mean. The peak age is where an average player at that position stops "
        f"improving. Positions with fewer than {MIN_AGE_SAMPLES} comparisons get no age adjustment."
    )
    st.write(
        "Age matters more when good players are hard to replace and production carries over. "
        f"Each of the next {AGE_HORIZON} seasons counts by (1 − free-agent depth) × persistence, "
        "compounded per year. Persistence is "
        "how much of one season's production carries into the next. Age factor is the weighted "
        "average of projected production relative to now. A factor of 1.000 means no adjustment. "
        "Unknown ages and team defenses have no age adjustment."
    )

    st.dataframe([
        {
            "Position": position, "Peak age": describe_peak(model),
            "Persistence": percent(model["persistence"]), "Free-agent depth": percent(model["replacement"]),
            "Future-season weight": percent(model["future_weight"]),
            "Consecutive-season comparisons": model["samples"],
        }
        for position, model in aging.items()
    ], hide_index=True)
    st.caption(
        "Sleeper supplies rosters, ages and game stats. [DynastyProcess](https://github.com/dynastyprocess/data) "
        "supplies overall NFL picks and missing ages, matched by Sleeper ID. Fantasy ownership includes IR and taxi squads."
    )


show_rankings()
