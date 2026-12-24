import pandas as pd
import requests
import streamlit as st

from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from league_history import load_capital
from needs import NEEDS_NOTE, Needs
from outlook import PROJECTION_NOTE, evaluate_trade
from season_data import get_league, get_players, roster_labels
from top_scorers import roster_player_ids
from trades import package_values, rank_by_need, suggestions
from trends import season_columns, season_trends


st.set_page_config(page_title="Trade Evaluator", layout="wide")
st.title("Trade Evaluator")
st.caption(
    "Build either side of a trade, balance the packages with players or draft picks, "
    "then compare each team's best starting lineup before and after."
)


def add_to_offer(team, other, offer):
    for rid, assets in ((team, offer.additions), (other, offer.offsets)):
        if assets:
            st.session_state[f"sends_{rid}"] = [*st.session_state[f"sends_{rid}"], *assets]


@st.fragment(run_every=60)
def show_trade():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        rankings, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load trade values: {error}")
        return
    if len(rosters) < 2:
        st.info("Trades need at least two league rosters.")
        return

    labels = roster_labels(rosters, users)
    owned = {roster["roster_id"]: roster_player_ids(roster) for roster in rosters}
    capital = load_capital(league, rosters, users, outlook)
    picks = capital.picks if capital else {}
    left, right = st.columns(2)
    first = left.selectbox("Team A", list(labels), format_func=labels.get)
    second = right.selectbox("Team B", [rid for rid in labels if rid != first], format_func=labels.get)
    timing = st.selectbox("Trade timing", ["Now", *outlook.targets],
                          format_func=lambda y: "Now" if y == "Now" else f"From the {y} season")
    start = None if timing == "Now" else timing
    last_pick = min((start or outlook.season) + 3, outlook.targets[-1])

    def options(roster_id):
        players = rankings[rankings.index.isin(owned[roster_id])].index.tolist()
        return players + [
            key for key, pick in picks.items() if capital.owners[key] == roster_id
            and (start is None or pick.year >= start)
            and pick.year <= last_pick and capital.forecasts[key]
        ]

    def describe(pid):
        if pid in picks:
            return picks[pid].label(labels)
        player = rankings.loc[pid]
        return f"{player['Player']} ({player['Pos']}, dynasty {player['Dynasty value']:.2f})"

    # Keys keep selections through the minute refresh, when values and their order can change.
    offers = {}
    for column, team in ((left, first), (right, second)):
        choices = options(team)
        key = f"sends_{team}"
        if any(asset not in choices for asset in st.session_state.get(key, [])):
            st.session_state[key] = [asset for asset in st.session_state[key] if asset in choices]
            st.warning("Removed assets unavailable for this team or trade date.")
        offers[team] = column.multiselect(f"{labels[team]} sends", choices, format_func=describe, key=key)
    gives, gets = offers[first], offers[second]
    if picks:
        st.caption(f"Picks show year, round and original team. Includes unspent picks through {last_pick}.")
    if not gives and not gets:
        st.info("Select players or picks to compare." if picks else "Select players to compare.")
        return

    slots = league["roster_positions"]
    needs = Needs(rosters, slots, rankings, outlook, capital, start)
    if not needs.values:
        st.warning("Not enough history to project this trade date.")
        return
    results, projections = evaluate_trade(rosters, slots, rankings, outlook, first, second, gives, gets, capital, needs)
    values = package_values(projections, capital, start)
    totals = {team: sum(values.get(key, 0) for key in assets) for team, assets in offers.items()}
    st.subheader("Package balance")
    st.caption(
        f"Projected production for {start or outlook.targets[0]}–{outlook.targets[-1]}, including bench players. "
        "Trade timing excludes earlier seasons and spent picks. This scenario holds today's rosters "
        "and pick ownership fixed until the deal. Package prices are separate from roster fit."
    )
    a, b = st.columns(2)
    for column, team in ((a, first), (b, second)):
        column.metric(f"{labels[team]} sends", f"{totals[team] / 100:.2f}")
    gap = abs(totals[first] - totals[second])
    missing = [describe(key) for key in gives + gets if key not in values]
    if missing:
        st.warning("Cannot balance this offer. No forecast for: " + ", ".join(missing))
    elif not gap:
        st.success("The packages have equal projected value.")
    else:
        team, other = sorted(totals, key=totals.get)
        available = set(options(team)) - set(offers[team])
        offsets = set(options(other)) - set(offers[other])
        suggestions_for_team = suggestions(gap, available, values, picks, offsets, outlook.positions)
        st.write(f"**{labels[team]}** sends {gap / 100:.2f} less. Suggested additions:")
        if not suggestions_for_team:
            st.warning("No available package of up to three additions improves the balance.")
        else:
            st.caption("Closest offers by asset type and individual position. We rank by the lower of the two "
                       "teams' gap relief, then combined relief, then price gap. Relief is for the full deal.")
        ranked = rank_by_need(suggestions_for_team, needs, team, other, offers[team], offers[other])
        for i, (offer, relief) in enumerate(ranked):
            description = f"{labels[team]} sends " + " + ".join(describe(key) for key in offer.additions)
            if offer.offsets:
                description += f"; {labels[other]} sends {describe(offer.offsets[0])}"
            st.button(
                f"Apply: {description} · price gap {offer.gap / 100:.2f} · "
                f"relief: {labels[first]} {relief[first]:+.2f}, {labels[second]} {relief[second]:+.2f}",
                key=f"balance_{team}_{i}", on_click=add_to_offer, args=(team, other, offer),
            )

    st.subheader("Starting lineup impact")
    left, right = st.columns(2)
    for column, team in ((left, first), (right, second)):
        column.subheader(labels[team])
        table = results[results["Roster"] == team].drop(columns="Roster")
        column.dataframe(table, hide_index=True)
        column.metric("Net gap relief", f"{table['Gap relief'].sum():+.2f}")
        future = table.loc[table["Season"] != "Now", "Change"]
        if start is None:
            column.metric("Starting value now", f"{table.iloc[0]['After']:.2f}", f"{table.iloc[0]['Change']:+.2f}")
        if len(future):
            column.metric(
                "Projected seasons improved", f"{(future > 0).sum()} of {len(future)}",
                f"{future.sum():+.2f} total",
            )

    rows = []
    history = season_trends(outlook.data, [pid for pid in gives + gets if pid not in picks])
    for pid in [*gives, *gets]:
        destination = labels[second] if pid in gives else labels[first]
        projected = values[pid] / 100 if pid in values else None
        if pid in picks:
            rows.append({
                "Asset": describe(pid), "To": destination, "Package value": projected,
                **{str(year): round(value, 2) for year, value in capital.forecasts[pid].items() if year in needs.values},
            })
            continue
        player = rankings.loc[pid]
        row = {
            "Asset": player["Player"], "To": destination, "Package value": projected,
            "Pos": player["Pos"], "Age": player["Age"], "Dynasty value": player["Dynasty value"],
            **history.loc[pid].to_dict(),
        }
        for year, projection in projections[pid].items():
            if year in needs.values:
                row[str(year)] = round(projection.value, 2)
        rows.append(row)
    st.subheader("Assets moving")
    config = season_columns(outlook.data) if not history.empty else {}
    st.dataframe(pd.DataFrame(rows), hide_index=True, column_config=config)
    st.caption(
        "Now uses each player's dynasty value. Future columns use projected value. Lineups are "
        "re-picked after the trade, including fantasy IR and taxi squads. Picks can improve "
        "a lineup only from their draft year onward. Roster limits and future moves aren't included."
    )
    st.subheader("Needs addressed by the trade")
    changes = []
    for team, other in ((first, second), (second, first)):
        team_changes = needs.changes(team, offers[team], offers[other])
        changes.extend({"Team": labels[team], **row} for row in team_changes)
    if changes:
        st.dataframe(pd.DataFrame(changes).round(2), hide_index=True)
    else:
        st.caption("Neither side has a measured gap before or after this offer.")
    st.caption(NEEDS_NOTE)
    st.caption(
        "Relief = gap before minus gap after, holding the pre-trade benchmark fixed. Positive closes a need; "
        "negative opens one. Each projected season from the trade onward counts once. "
        f"Current-season weight: {needs.weights.get(None, 0):.0%} (remaining share of an in-progress season only)."
    )
    with st.expander("How projections work"):
        st.write(PROJECTION_NOTE)
        if capital:
            st.write(capital.source)
            st.caption("Round averages value picks. Lineups replay individual outcomes at their actual positions.")
            st.dataframe(capital.evidence, hide_index=True)


show_trade()
