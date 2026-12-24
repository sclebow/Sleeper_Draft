## This is an app that uses the Sleeper Fantasy Football API to create a draft board.
## It uses Streamlit for the GUI

import truststore
truststore.inject_into_ssl()

import json
import streamlit as st
from sleeper_wrapper import League
import requests
from urllib.parse import quote_plus

from draft_board import compatible_mocks, draft_board, mock_movement, project_picks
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
    text = board.to_csv(sep="\t", header=False, index=False, lineterminator="\n")
    copy_text = json.dumps(text).replace("<", "\\u003c")
    if "player" in board:
        board["youtube_highlights"] = board["player"].apply(
            lambda player: "https://www.youtube.com/results?search_query=" + quote_plus(player + " highlights")
            if player else None
        )
    config = {"shortened": "Pick", "current_owner": "Owner", "player": "Player", "position": "Position",
              "school": "School", "youtube_highlights": st.column_config.LinkColumn("Video", display_text="Highlights")}
    st.dataframe(board, column_config=config, hide_index=True)

    # Plain-text copy button: tab-separated rows, no headers, no highlights column.
    st.iframe(
        f"""
        <button id="copy-btn" style="padding:6px 12px;cursor:pointer;">Copy text</button>
        <script>
        const text = {copy_text};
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
        st.dataframe(picks.drop(columns="current_owner"), column_config=config, hide_index=True)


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
    editions = compatible_mocks(mocks, picks)
    if editions.empty:
        st.info(f"No dated non-premium Superflex mock with picks is available for {year}.")
    else:
        mock = editions.iloc[0]
        board = project_picks(board, picks[picks["mock_id"] == mock["mock_id"]])
        st.markdown(f"Mock draft used: [{mock['title']}]({mock['url']})")
        if len(editions) > 1:
            movement = mock_movement(editions, picks)
            with st.expander("Mock draft movement"):
                st.caption(f"Compared with {editions.iloc[1]['title']}. Positive means picked earlier. "
                           "Only unique player and position matches in both mocks count.")
                if movement.empty:
                    st.info("No matching selections in these two mocks.")
                else:
                    st.dataframe(movement, hide_index=True)
except (requests.RequestException, ValueError) as error:
    st.warning(f"Showing pick ownership without mock projections: {error}")

show_board(board)
