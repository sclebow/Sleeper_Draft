## This is an app that uses the Sleeper Fantasy Football API to create a draft board.
## It uses Streamlit for the GUI

import truststore
truststore.inject_into_ssl()

import json
import streamlit as st
import streamlit.components.v1 as components
from sleeper_wrapper import League
import requests
from urllib.parse import quote_plus

from draft_board import draft_board, latest_mock, project_picks
from league_config import DEFAULT_LEAGUE_ID
from mock_draft_scraper import scrape_dynasty_nerds

st.set_page_config(
    page_title="Sleeper Draft Board",
    layout="wide",
)

@st.cache_data(ttl=21600) # Cache league data for 6 hours
def get_data(league_id):
    league = League(league_id)
    return league.get_league(), league.get_users(), league.get_traded_picks(), league.get_rosters()


@st.cache_data(ttl=21600)
def get_mock_draft_data(year):
    return scrape_dynasty_nerds(year=year)


def show_board(board):
    board = board.drop(columns="overall_pick").fillna("")
    copy_text = board.to_csv(sep="\t", header=False, index=False, lineterminator="\n")
    if "player" in board:
        board["youtube_highlights"] = board["player"].apply(
            lambda player: f'<a href="https://www.youtube.com/results?search_query={quote_plus(player + " highlights")}" '
            'target="_blank">Highlights</a>' if player else ""
        )
    st.markdown(board.to_html(escape=False, index=False), unsafe_allow_html=True)

    # Plain-text copy button: tab-separated rows, no headers, no highlights column.
    components.html(
        f"""
        <button id="copy-btn" style="padding:6px 12px;cursor:pointer;">Copy text</button>
        <script>
        const text = {json.dumps(copy_text)};
        const btn = document.getElementById("copy-btn");
        btn.addEventListener("click", async () => {{
            try {{
                await navigator.clipboard.writeText(text);
            }} catch (e) {{
                const ta = document.createElement("textarea");
                ta.value = text;
                document.body.appendChild(ta);
                ta.select();
                document.execCommand("copy");
                ta.remove();
            }}
            btn.textContent = "Copied!";
            setTimeout(() => btn.textContent = "Copy text", 1500);
        }});
        </script>
        """,
        height=45,
    )

    for current_owner, picks in board.groupby("current_owner", sort=False):
        st.subheader(current_owner)
        st.markdown(picks.drop(columns="current_owner").to_html(escape=False, index=False), unsafe_allow_html=True)


try:
    league_data, users, trades, rosters = get_data(DEFAULT_LEAGUE_ID)
    year = int(league_data["season"]) + 1
    board = draft_board(league_data["settings"], rosters, users, trades, year)
except (requests.RequestException, ValueError) as error:
    st.error(f"Could not project the draft order: {error}")
    st.stop()

st.subheader(f"{year} Draft Board")
st.caption(
    "Projected from win percentage (ties count half), then points for. Non-playoff teams pick "
    "by lowest max points first, followed by playoff teams in reverse regular-season order."
)
try:
    mocks, picks = get_mock_draft_data(year)
    mock = latest_mock(mocks, picks)
    if mock is None:
        st.info(f"No dated non-premium Superflex mock with picks is available for {year}.")
    else:
        board = project_picks(board, picks[picks["mock_id"] == mock["mock_id"]])
        st.markdown(f"Mock draft used: [{mock['title']}]({mock['url']})")
except (requests.RequestException, ValueError) as error:
    st.warning(f"Showing pick ownership without mock projections: {error}")

show_board(board)
