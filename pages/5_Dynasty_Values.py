import requests
import streamlit as st

from dynasty import (
    AGE_HORIZON,
    DRAFT_GAMES,
    MIN_AGE_SAMPLES,
    MIN_SEASON_GAMES,
    TIER_MINIMUMS,
    dynasty_rankings,
)
from dynasty_data import HISTORY_YEARS, get_draft_profiles, historical_seasons, scoring_history
from league_config import DEFAULT_LEAGUE_ID
from season_data import get_league, get_players, roster_labels


st.set_page_config(page_title="Dynasty Values", layout="wide")
st.title("Dynasty Values")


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
        scoring = league["scoring_settings"]
        with st.spinner("Comparing player production and NFL draft capital..."):
            try:
                current = scoring_history(str(season), scoring, live=True)
            except (requests.RequestException, ValueError) as error:
                st.warning(f"Excluding {season} because scoring history is incomplete: {error}")
                current = []
            history = historical_seasons(season, scoring)
        if not current and not any(history.values()) and not profiles:
            raise ValueError("No scoring or draft history available.")
        rankings, trends, aging = dynasty_rankings(
            get_players(), rosters, league["roster_positions"], profiles, current, *history.values()
        )
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load dynasty values: {error}")
        return

    st.caption(
        f"{season}: {len(current)} weeks with results · {sum(bool(year) for year in history.values())} "
        "prior seasons available · Checks for final scores every minute. Only league-eligible players "
        "on NFL teams are shown. Filters preserve overall ranks and tiers."
    )
    show_table(rankings, roster_labels(rosters, users))
    with st.expander("Which positions are easiest to replace?"):
        show_waivers(aging, len(rosters))
    with st.expander("How dynasty value is estimated"):
        show_model(season, trends, aging)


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
            "Position": pos, "Starter range": model["starters"], "Waiver discount": percent(model["discount"]),
            "Free-agent depth": percent(model["replacement"]),
            "Top-5 FA weeks": percent(model["top_five_rate"]),
            "Weekly FA level": percent(model["weekly_level"]),
        }
        for pos, model in sorted(models.items(), key=lambda item: -item[1]["discount"])
    ], hide_index=True)
    st.write(
        f"Starter range is {team_count} teams times the number of dedicated starting slots, "
        "using one slot per team for flex-only positions. Free-agent depth compares that many "
        "available players with the same number overall by weighted total points. We average "
        "the ratios rank by rank, counting missing replacements as zero."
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


def show_model(season, trends, aging):
    st.write(
        "For each position, we replay past games in order and predict each player's next score "
        f"from earlier games only. We test zero to {HISTORY_YEARS} prior seasons with "
        "annual weights from 1% to 100%. We use the fewest prior years that minimize mean absolute "
        "error on the same targets. We start with the latest season with scoring at that position. "
        "Each year back applies the weight again; earlier scores are excluded. "
        "Without comparisons we include one prior season at full weight. Byes, missed games and "
        "zero-point games are skipped. Negative scores count."
    )
    st.dataframe([
        {
            "Position": position, "Latest season": season - trend.latest_lag if trend.latest_lag is not None else None,
            "Prior years": trend.years,
            "Annual weight": percent(trend.rate), "Next-game comparisons": trend.samples,
            "Mean absolute error": round(trend.error, 2) if trend.error is not None else None,
        }
        for position, trend in trends.items()
    ], hide_index=True)
    st.write(
        "This is a relative score, not a trade price. A score of 100 represents the production "
        "of a top player at the position before age, draft and waiver adjustments. Scores can exceed 100. "
        "Each position's benchmark is the combined weighted points per game of its starter range "
        "by weighted total points, including ties. We compare players only with others at the same position, "
        "never with a flex pool. Best pos shows which position gives the highest value after all "
        "adjustments. Weighted Pts/G and Pos benchmark use that position. GP counts nonzero games "
        "in the selected window once."
    )
    st.write(
        f"Production is weighted points divided by the benchmark and by (weighted games + {DRAFT_GAMES}). "
        f"Draft credit adds 64 / (63 + overall pick) times {DRAFT_GAMES} / ({DRAFT_GAMES} + all nonzero games "
        "in the loaded seasons). Older games reduce draft credit even after their scores stop predicting "
        "production. Undrafted or unmatched players get no draft credit."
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
        "the share of each year's deviation from average carried forward, limited to 0–100%. Age factor is the weighted "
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
