import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from dynasty_data import DynastyData
from outlook import Outlook
from test_capital import LEAGUE, OLD, ROSTERS, USERS
from test_outlook import steady_league
from waivers import pickup_history, waiver_tables


def move(key, week, adds, drops=None, kind="waiver", bid=None):
    return {"transaction_id": key, "leg": week, "type": kind, "status": "complete",
            "adds": adds, "drops": drops, "settings": {"waiver_bid": bid}}


class WaiverTests(unittest.TestCase):
    def test_only_owned_weeks_count_and_trades_do_not_start_another_pickup(self):
        players = {pid: {"name": pid, "positions": ["RB"], "team": ""} for pid in ("x", "y", "z")}
        scores = [{"x": n, "y": 10, "z": 0} for n in range(1, 8)]
        outlook = Outlook(players, ["RB"], 2, DynastyData(2025, scores, {}, {}, 0), {"RB": 0.5})
        rosters = [{**ROSTERS[0], "players": ["x"]}, {**ROSTERS[1], "players": ["z"]}]
        moves = [
            move("trade", 7, {"x": 1}, {"x": 2}, "trade"),
            move("sign", 4, {"x": 2}, kind="free_agent"),
            move("drop", 3, None, {"x": 1}, "free_agent"),
            move("claim", 1, {"x": 1}, bid=6),
            move("miss", 1, {"z": 2}, bid=0),
        ]
        names, pickups = pickup_history([(LEAGUE, rosters, USERS)], {2025: moves}, {}, outlook)
        board, _, details = waiver_tables(names, pickups, outlook.games)
        self.assertEqual(details["Points"].tolist(), [0, 2, 11])
        self.assertEqual(details["Status"].tolist(), ["Retained", "Dropped", "Traded"])
        # 49 points is an average starter's season. The two stints never overlap.
        self.assertEqual(details["Realized"].tolist(), [0, 2.04, 11.22])
        self.assertEqual(board.set_index("Team").at["Ann", "FAAB"], 6)
        claims, _, _ = waiver_tables(names, pickups, outlook.games, "Waiver")
        self.assertEqual(claims["Adds"].sum(), 2)
        self.assertEqual(claims.iloc[0]["Team"], "Ann")
        self.assertEqual(claims.iloc[0]["Gross edge/add"], 2.04)
        self.assertEqual(claims.iloc[0]["Edge per add"], 0)

    def test_faab_changes_rank_for_identical_production_and_counts_a_shared_bid_once(self):
        players = {pid: {"name": pid, "positions": ["RB"], "team": "LV"} for pid in "abcd"}
        scores = [{"a": 10, "b": 10, "c": 1, "d": 1}] * 5
        outlook = Outlook(players, ["RB"], 2, DynastyData(2025, scores, {}, {}, 0), {"RB": 1})
        league = {**LEAGUE, "settings": {"waiver_budget": 100}}
        rosters = [{**ROSTERS[0], "players": ["a", "c", "d"]}, {**ROSTERS[1], "players": ["b"]}]
        events = {2025: [move("bundle", 5, {"c": 1, "d": 1}, bid=5),
                         move("cheap", 1, {"b": 2}, bid="10"), move("expensive", 1, {"a": 1}, bid=30)]}
        names, pickups = pickup_history([(league, rosters, USERS)], events, {}, outlook)
        board, annual, details = waiver_tables(names, pickups, outlook.games)
        # Both produced 80. At 160/40 = 4 value per dollar, net values are -40 and +40.
        self.assertEqual(board["Team"].tolist(), ["Bo", "Ann"])
        self.assertEqual(board["Edge per add"].tolist(), [80, -80])
        self.assertEqual(board["Gross edge/add"].tolist(), [0, 0])
        self.assertEqual(board["FAAB"].tolist(), [10, 35])
        self.assertEqual(board["Paid value/$"].tolist(), [8, 2.67])
        self.assertEqual(annual.set_index("Team").at["Ann", "Budget used"], 0.35)
        self.assertEqual(details["Net value"].dropna().tolist(), [-40, 40])
        gross, _, _ = waiver_tables(names, pickups, outlook.games, adjust=False)
        self.assertEqual(gross["Rank"].tolist(), [1, 1])

    def test_missing_bid_does_not_get_free_credit(self):
        players, data = steady_league()
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        moves = [move("unknown", 1, {"s23": 1}), move("signed", 1, {"s22": 2}, kind="free_agent"),
                 move("paid", 1, {"s1": 1}, bid=5)]
        names, pickups = pickup_history([(LEAGUE, ROSTERS, USERS)], {2025: moves}, {}, outlook)
        board, _, details = waiver_tables(names, pickups, outlook.games)
        self.assertEqual(board["Rated"].sum(), 3)
        self.assertEqual(board["Compared"].sum(), 2)
        self.assertEqual(details.set_index("Player").at["s22", "FAAB"], 0)
        self.assertTrue(pd.isna(details.set_index("Player").at["s23", "Net value"]))

    def test_more_efficient_bids_show_improvement_even_with_unchanged_production(self):
        players, data = steady_league()
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        seasons = [(LEAGUE, ROSTERS, USERS), (OLD, ROSTERS, USERS), ({**OLD, "season": "2023"}, ROSTERS, USERS)]
        events = {
            year: [move("a", 1, {"s23": 1}, bid=bid), move("b", 1, {"s22": 2}, bid=10)]
            for year, bid in [(2023, 30), (2024, 5), (2025, 50)]
        }
        names, pickups = pickup_history(seasons, events, {}, outlook)
        board, _, _ = waiver_tables(names, pickups, outlook.games)
        ann = board.set_index("Team").loc["Ann"]
        self.assertGreater(ann["Edge change"], 0)
        self.assertEqual(ann["To"], "2024")
        gross, _, _ = waiver_tables(names, pickups, outlook.games, adjust=False)
        self.assertEqual(gross.set_index("Team").at["Ann", "Edge change"], 0)

    def test_retained_value_follows_the_manager_but_stops_across_missing_logs(self):
        players, data = steady_league()
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        past = [{**ROSTERS[0], "roster_id": 9}, ROSTERS[1]]
        seasons = [(LEAGUE, ROSTERS, USERS), (OLD, past, [{**USERS[0], "display_name": "Older"}, USERS[1]])]
        events = {2024: [move("pickup", 2, {"s23": 9})], 2025: []}
        names, pickups = pickup_history(seasons, events, {}, outlook)
        self.assertEqual(names["a"], "Ann")
        self.assertEqual(pickups[0]["Points"], 43 * (4 + 3))
        self.assertGreater(pickups[0]["Potential"], 0)
        self.assertGreater(pickups[0]["Realized"], pickups[0]["First season"])
        del events[2025]
        _, pickups = pickup_history(seasons, events, {}, outlook)
        self.assertEqual(pickups[0]["Points"], 43 * 4)
        self.assertIsNone(pickups[0]["Potential"])

    def test_edge_accounts_for_weeks_available_and_change_excludes_partial_year(self):
        players = {pid: {"name": pid, "positions": ["RB"], "team": "LV"} for pid in ("a", "b", "top")}

        def season(a, b):
            return [{"top": 25, "a": a, "b": b}] * 4

        data = DynastyData(2025, season(1, 8), {2024: season(7, 3), 2023: season(2, 4)}, {}, 1)
        outlook = Outlook(players, ["RB"], 1, data, {"RB": 1})
        rosters = [{**r, "players": [r["owner_id"]]} for r in ROSTERS]
        seasons = [({**LEAGUE, "season": str(y)}, rosters, USERS) for y in (2025, 2024, 2023)]
        events = {y: [move("late", 3, {"b": 2}, bid=0), move("early", 2, {"a": 1}, bid=0)]
                  for y in (2023, 2024, 2025)}
        names, pickups = pickup_history(seasons, events, {}, outlook)
        names["idle"] = "No moves"
        board, annual, _ = waiver_tables(names, pickups, outlook.games)
        ann = annual[annual["Team"] == "Ann"]
        self.assertEqual(ann["Edge per add"].tolist(), [-4, 8, -11.2])
        self.assertEqual(board.set_index("Team").at["Ann", "Edge change"], 12)
        self.assertTrue(pd.isna(board.set_index("Team").at["No moves", "Rank"]))

    def test_unrated_adds_and_no_opposing_pickups_are_not_losses(self):
        players, data = steady_league()
        data = data._replace(current_weeks=(1, 2, 4), partial_weeks=(4,))
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        events = {2025: [move("pending", 2, {"s22": 2}), move("rated", 1, {"s23": 1})]}
        names, pickups = pickup_history([(LEAGUE, ROSTERS, USERS)], events, {}, outlook)
        board, _, details = waiver_tables(names, pickups, outlook.games)
        self.assertEqual(board["Rated"].sum(), 1)
        self.assertTrue(board["Edge per add"].isna().all())
        self.assertEqual(details.loc[0, "Points"], 43)
        self.assertTrue(pd.isna(details.loc[1, "Realized"]))

    def test_page_follows_renewals_and_filters_completed_claims(self):
        players, data = steady_league()
        older = {**OLD, "season": "2023", "league_id": "older"}
        old = {**OLD, "previous_league_id": "older"}

        def records(path):
            if path.endswith(("/transactions/1", "/transactions/2")):
                return [move("a", 1, {"s23": 1}, bid=3), move("b", 1, {"s2": 2}, kind="free_agent"),
                        {**move("failed", 1, {"s1": 1}, bid=99), "status": "failed"}]
            return []

        with (
            patch("season_data.get_league", return_value=(LEAGUE, ROSTERS, USERS)),
            patch("league_history.get_league", side_effect=lambda key: (old if key == "old" else older, ROSTERS, USERS)),
            patch("league_history.records", side_effect=records),
            patch("season_data.get_players", return_value=players),
            patch("season_data.get_schedule", return_value=[]),
            patch("dynasty_data.load_dynasty_data", return_value=data),
        ):
            app = AppTest.from_file("main.py", default_timeout=30).switch_page("app_pages/16_Waiver_History.py").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value["Adds"].tolist(), [3, 3])
            self.assertEqual(app.dataframe[0].value["FAAB"].sum(), 9)
            self.assertTrue(app.toggle[0].value)
            app.selectbox[1].select("a").run()
            self.assertEqual(len(app.get("vega_lite_chart")), 3)
            app.selectbox[1].select("b").run()
            app.selectbox[2].select("2024").run()
            self.assertEqual(app.dataframe[2].value["Player"].tolist(), ["s2"])
            app.selectbox[0].select("Waiver").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value["Adds"].sum(), 3)
            self.assertTrue(app.dataframe[0].value["Rank"].isna().all())
