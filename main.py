## Sleeper league dashboard: sidebar navigation for the draft board, league tools and dynasty insights.

import streamlit as st


def page(path, title, url_path=None, default=False):
    return st.Page(path, title=title, url_path=url_path, default=default)


st.navigation({
    "": [
        page("app_pages/0_Draft_Board.py", "Draft Board", default=True),
        page("app_pages/1_Top_Scorers.py", "Top Scorers", "Top_Scorers"),
        page("app_pages/2_Points_Allowed.py", "Points Allowed", "Points_Allowed"),
        page("app_pages/3_Suggested_Lineup.py", "Suggested Lineup", "Suggested_Lineup"),
        page("app_pages/4_Free_Agent_Adds.py", "Free Agent Adds", "Free_Agent_Adds"),
        page("app_pages/5_Dynasty_Values.py", "Dynasty Values", "Dynasty_Values"),
        page("app_pages/6_Position_Development.py", "Position Development", "Position_Development"),
        page("app_pages/7_Dynasty_Free_Agent_Adds.py", "Dynasty Free Agent Adds", "Dynasty_Free_Agent_Adds"),
    ],
    "Dynasty Insights": [
        page("app_pages/8_Team_Power_Rankings.py", "Team Power Rankings", "Team_Power_Rankings"),
        page("app_pages/9_Contention_Windows.py", "Contention Windows", "Contention_Windows"),
        page("app_pages/15_Team_Needs.py", "Team Needs", "Team_Needs"),
        page("app_pages/10_Trade_Evaluator.py", "Trade Evaluator", "Trade_Evaluator"),
        page("app_pages/11_Buy_Low_Sell_High.py", "Buy Low, Sell High", "Buy_Low_Sell_High"),
        page("app_pages/12_Career_Longevity.py", "Career Longevity", "Career_Longevity"),
        page("app_pages/13_Draft_History.py", "Draft History", "Draft_History"),
        page("app_pages/14_Trade_History.py", "Trade History", "Trade_History"),
        page("app_pages/16_Waiver_History.py", "Waiver History", "Waiver_History"),
    ],
}).run()
