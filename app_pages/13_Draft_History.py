import requests
import streamlit as st

from drafting import draft_trends
from dynasty_data import load_insights
from league_config import DEFAULT_LEAGUE_ID
from league_history import league_seasons, load_drafts
from returns import RETURN_NOTE, draft_report
from season_data import get_league, get_players


st.set_page_config(page_title="Draft History", layout="wide")
st.title("Draft History")
st.caption("Compare each draft class by what the picks have produced and what they could still return.")


@st.fragment(run_every=60)
def show_drafts():
    try:
        league, rosters, users = get_league(DEFAULT_LEAGUE_ID)
        drafts = [d for d in load_drafts(league_seasons(league, rosters, users)) if d.complete and d.selections]
        if not drafts:
            st.info("No completed drafts with selections found in this league or its previous seasons.")
            return
        _, outlook = load_insights(league, rosters, get_players())
    except (requests.RequestException, ValueError) as error:
        st.error(f"Could not load draft history: {error}")
        return

    def label(index):
        draft = drafts[index]
        return f"{draft.year} · {len(draft.selections)} picks · {draft.draft_id}"

    draft = drafts[st.selectbox("Completed draft", range(len(drafts)), format_func=label)]
    reports = {d.draft_id: draft_report(d, outlook) for d in drafts}
    teams, picks = reports[draft.draft_id]
    st.subheader("Return by drafting team")
    st.dataframe(teams.drop(columns="Roster"), hide_index=True)
    st.caption("vs round avg compares each pick with the mean total return in its own round, then sums the differences.")
    st.subheader("Pick by pick")
    team = st.selectbox("Drafting team", list(draft.labels), index=None, format_func=draft.labels.get,
                        placeholder="All teams")
    if team is not None:
        picks = picks[picks["Roster"] == team]
    st.dataframe(picks.drop(columns="Roster"), hide_index=True)
    st.caption(RETURN_NOTE)

    st.header("Drafting trends across all completed drafts")
    skill, seasons, league_trends, strategies = draft_trends([(d, reports[d.draft_id][1]) for d in drafts])
    st.subheader("Drafting skill by team")
    st.dataframe(skill, hide_index=True)
    st.caption(
        "Edge is the average per-pick difference from other teams in the same draft and round. "
        "Realized edge uses production so far. Return edge includes potential. Above peers is the "
        "percentage of comparable picks with positive return edge. Change compares the latest and "
        "earliest comparable seasons. Picks without peers are excluded, not counted as losses."
    )
    st.subheader("Season-by-season results")
    if not seasons.empty and seasons["Compared"].gt(0).any():
        comparable = seasons[seasons["Compared"] > 0]
        name = st.selectbox("Compare draft results for", comparable["Team"].unique())
        trend = comparable[comparable["Team"] == name].copy()
        trend["Season"] = trend["Season"].astype(str)
        st.bar_chart(trend, x="Season", y=["Realized edge", "Return edge"], stack=False,
                     y_label="Per-pick edge vs. round peers")
        st.caption("Above zero beats the round's other managers. Seasons with no comparable picks are omitted.")
    st.dataframe(seasons, hide_index=True)
    st.caption("Managers are linked by Sleeper ID across team renames, using roster ID when no owner is recorded. "
               "Small samples and younger draft classes are less conclusive.")
    st.subheader("League drafting patterns")
    st.dataframe(league_trends, hide_index=True)
    st.subheader("What each team tends to target")
    st.dataframe(strategies, hide_index=True)
    st.caption(
        "Position counts show selections, not roster slots. A lean is the largest excess share versus "
        "other teams drafting in the same rounds, in percentage points (pp). Age compares known ages "
        "at selection in those rounds. These patterns suggest preferences, not intent."
    )


show_drafts()
