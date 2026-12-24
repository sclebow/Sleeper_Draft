"""Observed scoring trends. Keep the calendar axis separate from forecast periods."""

from statistics import mean

import pandas as pd
import requests
import streamlit as st

from dynasty import season_games
from season_analysis import completed_weeks
from season_data import get_matchups, get_schedule
from top_scorers import lineup_slots, slot_label


def score_columns(weeks):
    return {
        "Scores": st.column_config.LineChartColumn(
            "Weekly points", help="Week order: " + ", ".join(map(str, sorted(weeks))),
        ),
        "Last vs prior": st.column_config.NumberColumn(
            format="%+.2f", help="Last recorded score minus the mean of earlier games shown. Byes are skipped.",
        ),
    }


def season_trends(data, ids):
    """Per-player points per nonzero scoring game in consecutive calendar years."""
    seasons = dict(data.history)
    if data.current:
        seasons[data.season] = data.current
    end = data.season if data.current else data.season - 1
    years = range(min(seasons, default=end), end + 1)
    totals = [season_games(seasons.get(year, [])) for year in years]
    rows = {}
    for pid in ids:
        scores = [year[pid][0] / year[pid][1] if pid in year else None for year in totals]
        change = None
        if len(scores) > 1 and None not in scores[-2:]:
            change = round(scores[-1] - scores[-2], 2)
        rows[pid] = {
            "Season PPG": [round(v, 2) if v is not None else None for v in scores],
            "PPG change": change,
        }
    return pd.DataFrame.from_dict(rows, orient="index", columns=["Season PPG", "PPG change"])


def season_columns(data):
    end = data.season if data.current else data.season - 1
    first = min(data.history, default=end)
    st.caption(f"Season PPG: {first}–{end}, oldest first, using nonzero games under league scoring. "
               f"Change compares {end} with {end - 1} only. Missing seasons are blank."
               + (f" {end} is in progress." if data.current and data.remaining else ""))
    return {
        "Season PPG": st.column_config.LineChartColumn(help="Points per scoring game by season"),
        "PPG change": st.column_config.NumberColumn(format="%+.2f"),
    }


def lineup_history(weekly, slots, teams, selected, slot):
    """Compare the actual starters at each slot, never today's roster or a hindsight optimizer."""
    starts = lineup_slots(slots)
    indices = [i for i, pos in enumerate(starts) if slot is None or pos == slot]
    rows = []
    for week, matchups in sorted(weekly.items()):
        scores = {}
        for matchup in matchups or []:
            points = matchup.get("starters_points") or []
            if not points and matchup.get("players_points"):
                by_player = matchup["players_points"]
                points = [0 if pid == "0" else by_player.get(pid) for pid in matchup.get("starters") or []]
            if len(points) != len(starts) or any(points[i] is None for i in indices):
                continue
            scores[matchup["roster_id"]] = sum(points[i] for i in indices)
        if scores.keys() != set(teams):
            continue
        average = mean(scores.values())
        rows.append({"Week": f"W{week:02}", "Starters": scores[selected], "League average": average,
                     "Margin": scores[selected] - average})
    return pd.DataFrame(rows)


def show_lineup_history(league, labels, team=None):
    if not st.toggle("Compare actual weekly starters with the league"):
        return
    if team is None:
        team = st.selectbox("Scoring history for", list(labels), format_func=labels.get)
    slots = league["roster_positions"]
    slot = st.selectbox("Starting slot", [None, *dict.fromkeys(lineup_slots(slots))],
                        format_func=lambda s: slot_label(s) if s else "Full lineup")
    try:
        weeks = completed_weeks(get_schedule(league["season"]))
        weekly = {w: get_matchups(league["league_id"], w) for w in weeks}
        history = lineup_history(weekly, slots, labels, team, slot)
    except (requests.RequestException, ValueError) as error:
        st.warning(f"Could not load historical starters: {error}")
        return
    if history.empty:
        st.info("No completed weeks with starter scores for every team.")
        return
    st.caption(f"{labels[team]} · {league['season']} · Sleeper starter points, not dynasty values. "
               "Repeated slots are summed. Weeks without full league data are omitted.")
    st.metric("Average weekly margin", f"{history['Margin'].mean():+.2f}",
              f"{(history['Margin'] > 0).sum()} of {len(history)} weeks above average", delta_color="off")
    if len(history) > 1:
        st.line_chart(history.round(2), x="Week", y=["Starters", "League average"], y_label="Fantasy points")
    else:
        st.bar_chart(history.round(2), x="Week", y=["Starters", "League average"], stack=False,
                     y_label="Fantasy points")
