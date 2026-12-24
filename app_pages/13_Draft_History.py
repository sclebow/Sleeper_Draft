import requests
import streamlit as st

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
    teams, picks = draft_report(draft, outlook)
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


show_drafts()
