import unittest
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from drafting import draft_trends
from needs import Needs, historical_needs, slot_values, trade_snapshot
from outlook import evaluate_trade
from picks import Draft
from test_capital import LEAGUE, OLD, ROSTERS, USERS, records
from test_outlook import FakeOutlook, projected, steady_league
from trades import Suggestion, package_values, rank_by_need


class NeedsTests(unittest.TestCase):
    def setUp(self):
        self.slots = ["RB", "WR", "BN"]
        self.rosters = [{"roster_id": 1, "players": ["a", "b"]},
                        {"roster_id": 2, "players": ["c", "d"], "taxi": ["e", "f"]}]
        positions = {pid: ["RB" if pid in "ace" else "WR"] for pid in "abcdef"}
        self.outlook = FakeOutlook({
            "a": projected(20, 100), "b": projected(100, 20),
            "c": projected(100, 100), "d": projected(100, 100),
            "e": projected(80, 80), "f": projected(80, 80),
        }, positions)
        self.outlook.data = SimpleNamespace(remaining=1, current=[{}, {}, {}])
        self.rankings = pd.DataFrame({"Dynasty value": [20, 100, 100, 100, 80, 80]}, index=list("abcdef"))

    def test_coverage_uses_legal_lineups_and_does_not_invent_unrated_years(self):
        values = {"dual": 30, "wide": 20, "back": 10, "other": 5, "edge": 15}
        positions = {"dual": ["RB", "WR"], "wide": ["WR"], "back": ["RB"], "other": ["RB"], "edge": ["LB"]}
        totals = slot_values(["RB", "RB", "WR", "FLEX", "IDP_FLEX", "BN"], positions, values, set(values))
        self.assertEqual(totals, {"RB": 40, "WR": 20, "FLEX": 5, "IDP_FLEX": 15})
        needs = Needs(self.rosters, [*self.slots, "QB"], self.rankings, self.outlook)
        report = needs.report(1).set_index("Position")
        self.assertEqual(report.loc["RB", "Gap now"], 40)
        self.assertEqual(report.loc["WR", "First projected gap"], "2027")
        self.assertEqual(report.loc["RB", "Years at/above avg"], 1)
        self.assertEqual(report.loc["QB", "Years rated"], 0)
        self.assertTrue(pd.isna(report.loc["QB", "2027"]))

    def test_need_at_deal_time_changes_preferred_equal_price_offer(self):
        options = [Suggestion(("f",), 0), Suggestion(("e",), 0)]
        now = Needs(self.rosters, self.slots, self.rankings, self.outlook)
        later = Needs(self.rosters, self.slots, self.rankings, self.outlook, start=2027)
        first, relief = rank_by_need(options, now, 2, 1, [], [])[0]
        self.assertEqual(first.additions, ("e",))
        self.assertEqual(relief, {1: 50, 2: 0})  # 40 next season, 40 x 1/4 this season.
        second, relief = rank_by_need(options, later, 2, 1, [], [])[0]
        self.assertEqual(second.additions, ("f",))
        self.assertEqual(relief, {1: 40, 2: 0})
        results, predictions = evaluate_trade(self.rosters, self.slots, self.rankings, self.outlook,
                                              1, 2, [], ["f"], needs=later)
        self.assertEqual(results["Season"].tolist(), ["2027", "2027"])
        self.assertEqual(results["Gap relief"].tolist(), [40, 0])
        self.assertEqual(package_values(predictions, None, start=2027)["f"], 8000)

    def test_historical_fit_reverses_later_transactions_and_excludes_future_scores(self):
        trade = {"transaction_id": "deal", "created": 100, "leg": 2, "roster_ids": [1, 2],
                 "adds": {"a": 1}, "drops": {"a": 2}}
        waiver = {"transaction_id": "waiver", "created": 200, "adds": {"late": 1}, "drops": {"a": 1}}
        rosters = [{"roster_id": 1, "players": ["b", "late"]}, {"roster_id": 2, "players": ["c"]}]
        log = [trade, waiver]
        before, after = trade_snapshot(rosters, log, trade, [], 2025)
        self.assertEqual(before, {1: {"b"}, 2: {"a", "c"}})
        self.assertEqual(after, {1: {"a", "b"}, 2: {"c"}})
        data = SimpleNamespace(season=2025, current=[{"a": 20, "b": 5, "c": 30}, {"b": 1000}],
                               current_weeks=(1, 2))
        outlook = SimpleNamespace(data=data, counts={"RB": 2}, positions={pid: ["RB"] for pid in "abc"})
        table, source = historical_needs(LEAGUE, rosters, log, trade, [], [], outlook)
        self.assertEqual(source, "2025 before week 2")
        self.assertEqual(table.set_index("Roster").loc[1, "Relief"], 50)
        data.current[1] = {"a": 2000, "c": 3000}
        pd.testing.assert_frame_equal(table, historical_needs(LEAGUE, rosters, log, trade, [], [], outlook)[0])
        with self.assertRaises(ValueError):
            trade_snapshot(rosters, [trade], trade, [], 2025)


class DraftTrendTests(unittest.TestCase):
    def test_skill_is_matched_by_round_and_manager_across_renames(self):
        def report(year, label, first, second):
            draft = Draft(year, str(year), {1: label, 2: "Bo", 3: "No picks"}, [], {}, True, True,
                          {1: "a", 2: "b", 3: "c"})
            return draft, pd.DataFrame([
                {"Roster": 1, "Team": label, "Position": "WR", "Round": 1, "Total": first,
                 "Realized": 10, "Draft age": 21},
                {"Roster": 2, "Team": "Bo", "Position": "RB", "Round": 1, "Total": second,
                 "Realized": 15, "Draft age": 23},
                {"Roster": 1, "Team": label, "Position": "QB", "Round": 2, "Total": 500,
                 "Realized": 400, "Draft age": None},
            ])
        skill, seasons, league, strategies = draft_trends([report(2025, "Ann", 40, 20), report(2024, "A", 10, 20)])
        teams = skill.set_index("Team")
        self.assertEqual(teams.loc["Ann", "Compared"], 2)
        self.assertEqual(teams.loc["Ann", "Above peers %"], 50)
        self.assertEqual(teams.loc["Ann", "Return edge"], 5)
        self.assertEqual(teams.loc["Ann", "Realized edge"], -5)
        self.assertEqual(teams.loc["Ann", "Change in edge"], 30)
        self.assertTrue(pd.isna(teams.loc["No picks", "Return edge"]))
        self.assertEqual(seasons[seasons["Team"] == "Ann"]["Return edge"].tolist(), [-10, 20])
        self.assertEqual(league.iloc[0]["Round 1"], "WR 1, RB 1")
        signal = strategies.set_index("Team").loc["Ann", "Implied strategy"]
        self.assertIn("WR", signal)
        self.assertIn("younger", signal)


class NeedsPageTests(unittest.TestCase):
    def test_selecting_team_and_future_window_removes_spent_picks_not_players(self):
        players, data = steady_league()
        with (
            patch("season_data.get_league", return_value=(LEAGUE, ROSTERS, USERS)),
            patch("league_history.get_league", return_value=(OLD, ROSTERS, USERS)),
            patch("league_history.records", side_effect=records),
            patch("season_data.get_players", return_value=players),
            patch("dynasty_data.load_dynasty_data", return_value=data),
            patch("trends.get_schedule", return_value=[{"week": 1, "status": "complete"},
                                                       {"week": 2, "status": "scheduled"}]),
            patch("trends.get_matchups", return_value=[
                {"roster_id": 1, "starters_points": [12]}, {"roster_id": 2, "starters_points": [8]},
            ]) as matchups,
        ):
            app = AppTest.from_file("main.py", default_timeout=30)
            app.switch_page("app_pages/15_Team_Needs.py").run()
            self.assertFalse(app.exception)
            app.selectbox[0].select(2).run()
            self.assertEqual(app.dataframe[0].value["Position"].tolist(), ["RB"])
            self.assertCountEqual(app.dataframe[1].value["Player"], ["s22", "s2"])
            matchups.assert_not_called()
            app.toggle[0].set_value(True).run()
            matchups.assert_called_once_with("new", 1)
            self.assertEqual(app.metric[0].value, "-2.00")
            app.switch_page("app_pages/10_Trade_Evaluator.py").run()
            app.multiselect[0].set_value(["s23", "pick:2026:1:2"]).run()
            app.selectbox[2].select(2027).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.multiselect[0].value, ["s23"])
            self.assertEqual(app.dataframe[0].value["Season"].iloc[0], "2027")
            self.assertIn("Weighted relief", app.dataframe[3].value)
