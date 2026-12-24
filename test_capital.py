import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dynasty_data import DynastyData
from league_history import league_seasons, load_drafts, load_trades
from outlook import Outlook, contention, evaluate_trade
from picks import Capital, Draft, Pick, inventory
from returns import cutoff_week, draft_report, first_unsettled_week, pick_results, player_return, trade_report, trade_trend
from test_outlook import steady_league
from trades import package_values, suggestions


LABELS = {1: "Ann", 2: "Bo"}
LEAGUE = {
    "season": "2025", "league_id": "new", "previous_league_id": "old", "settings": {"draft_rounds": 2},
    "roster_positions": ["RB"], "scoring_settings": {},
}
OLD = {**LEAGUE, "season": "2024", "league_id": "old", "previous_league_id": None}
ROSTERS = [{"roster_id": 1, "owner_id": "a", "players": ["s23", "s1"]},
           {"roster_id": 2, "owner_id": "b", "players": ["s22", "s2"]}]
USERS = [{"user_id": "a", "display_name": "Ann"}, {"user_id": "b", "display_name": "Bo"}]
TRANSFER = {"season": "2026", "round": 1, "roster_id": 2, "owner_id": 1, "previous_owner_id": 2}
TRADE = {
    "transaction_id": "deal", "type": "trade", "status": "complete", "roster_ids": [1, 2],
    "adds": {"s1": 2}, "drops": {"s1": 1}, "leg": 2,
    "draft_picks": [{**TRANSFER, "season": "2024"}, TRANSFER],
}


def selection(pid, slot, roster, number=1):
    return {
        "draft_slot": slot, "roster_id": roster, "player_id": pid, "round": number,
        "pick_no": 2 * (number - 1) + slot,
    }


def records(path):
    if path == "league/old/drafts":
        return [{"draft_id": "past", "season": "2024", "status": "complete",
                 "settings": {"player_type": 1}, "slot_to_roster_id": {"1": 1, "2": 2}}]
    if path == "draft/past/picks":
        return [selection("retired", 1, 2), selection("s23", 2, 1), selection("s2", 1, 1, 2)]
    if path == "league/new/traded_picks":
        return [TRANSFER]
    if path.endswith("/transactions/2") or path.endswith("/transactions/3"):
        return [TRADE, {**TRADE, "type": "waiver"}, {**TRADE, "status": "failed"}]
    if path == "league/new/drafts" or "/transactions/" in path:
        return []
    raise AssertionError(path)


class CapitalTests(unittest.TestCase):
    def test_trade_between_weeks_uses_the_last_completed_week_only_for_pretrade_fit(self):
        schedule = [{"week": 1, "date": "2024-12-30"}, {"week": 2, "date": "2025-01-02"}]
        deal = {"created": 1735689600000, "leg": 1}
        self.assertEqual(cutoff_week(deal, schedule), 1)
        self.assertEqual(first_unsettled_week(deal, schedule), 2)

    def test_trade_history_follows_one_side_oldest_first_and_omits_unpriced_deals(self):
        def side(day, rid, value):
            return {"Date": day, "Roster": rid, "Net realized": 2, "Net potential": value,
                    "Net total": None if value is None else 2 + value}
        trend = trade_trend([side("Fri", 1, -5), side("Thu", 1, None), side("Tue", 2, -3), side("Tue", 1, 3)], 1)
        self.assertEqual(trend["Net total"].tolist(), [5, 2])
        self.assertEqual(trend["Net realized"].tolist(), [2, 4])

    def setUp(self):
        players = {pid: {"name": pid, "positions": ["RB"], "team": "LV"} for pid in ("old", "young", "retired")}
        players["retired"]["team"] = ""
        history = {2024: [{"old": 20, "young": 10, "retired": 0}] * 4,
                   2023: [{"old": 10, "young": 10, "retired": 10}] * 4}
        self.outlook = Outlook(players, ["RB"], 2, DynastyData(2025, [], history, {}, 18), {"RB": 0.75})
        self.draft = Draft(2024, "past", LABELS, [selection("old", 2, 1), selection("retired", 1, 2)],
                           {1: 1, 2: 2}, True, True)
        self.p1, self.p2 = Pick(2026, 1, 1), Pick(2026, 1, 2)

    def test_unspent_inventory_follows_original_pick_through_transfers(self):
        live = Draft(2025, "live", LABELS, [selection("old", 2, 1)], {1: 1, 2: 2}, True, False)
        owners = inventory(LEAGUE, ROSTERS, [live, self.draft], [TRANSFER], [2024, 2025, 2026])
        self.assertNotIn(Pick(2025, 1, 2), owners)
        self.assertNotIn(Pick(2024, 1, 1), owners)
        self.assertEqual(owners[self.p2], 1)
        self.assertEqual(owners[Pick(2026, 2, 2)], 2)
        self.assertEqual(len(owners), 7)

    def test_startup_uses_historical_rookies_not_veteran_startup_selections(self):
        players, data = steady_league()
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        startup = Draft(2024, "startup", LABELS, [selection("s23", 1, 1)], {1: 1}, False, True)
        capital = Capital(outlook, [startup], 2, 2, {self.p1: 1})
        self.assertGreater(capital.forecasts[self.p1.key][2026], 0)
        self.assertLess(capital.forecasts[self.p1.key][2026], outlook.production("s23", 2024))

    def test_pick_returns_include_busts_and_only_add_improvements_from_draft_year(self):
        from test_outlook import TeamTests

        capital = Capital(self.outlook, [self.draft], 2, 1, {self.p1: 1, self.p2: 2})
        # One outcome worth 100, one worth zero. A 60-point starter only gains (100 - 60)/2.
        self.assertEqual(list(capital.forecasts[self.p1.key]), [2026])
        self.assertAlmostEqual(capital.forecasts[self.p1.key][2026], 50)
        with patch.object(self.outlook, "project", return_value={}):
            table, years, _ = contention(ROSTERS, ["RB"], self.outlook, capital)
        self.assertEqual(years, [2026])
        self.assertEqual(table["2026"].tolist(), [50, 50])
        self.assertAlmostEqual(capital.lineup(["RB"], {"x": ["RB"]}, {"x": 60}, {"x", self.p1.key}, 2026), 80)
        self.assertEqual(capital.lineup(["RB"], {"x": ["RB"]}, {"x": 60}, {"x", self.p1.key}, 2025), 60)
        results, _ = evaluate_trade(TeamTests.rosters, ["RB"], TeamTests.rankings, self.outlook,
                                    1, 2, [self.p1.key], [], capital)
        changes = results.set_index(["Roster", "Season"])["Change"]
        self.assertEqual(changes[1, "Now"], 0)
        self.assertEqual(changes[1, "2026"], -50)
        with self.assertRaises(ValueError):
            evaluate_trade(TeamTests.rosters, ["RB"], TeamTests.rankings, self.outlook,
                           1, 2, [self.p2.key], [], capital)

    def test_balancing_includes_mixed_packages_without_reusing_assets(self):
        capital = Capital(self.outlook, [self.draft], 2, 1, {self.p1: 1})
        values = package_values({}, capital)
        values.update({"x": 2000, "y": 4200, "too big": 15000, "already sent": 7000})
        offers = suggestions(7000, {"x", "y", self.p1.key, "too big", "unknown"}, values, capital.picks)
        self.assertEqual(set(offers[0].additions), {"x", self.p1.key})
        self.assertEqual(offers[0].gap, 0)
        self.assertTrue(all(offer.gap < 7000 for offer in offers))
        self.assertEqual(suggestions(0, values, values, capital.picks), [])
        counter = suggestions(800, {self.p1.key}, values, capital.picks, {"y"})
        self.assertEqual(counter[0].offsets, ("y",))
        self.assertEqual(counter[0].gap, 0)

    def test_history_combines_production_and_forecasts_and_preserves_the_week_boundary(self):
        players, data = steady_league()
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        draft = Draft(2024, "d", LABELS, records("draft/past/picks"), {1: 1, 2: 2}, True, True)
        teams, picks = draft_report(draft, outlook)
        by_player = picks.set_index("Asset")
        self.assertEqual(by_player.loc["retired", "Points"], 15 * 9)
        self.assertGreater(by_player.loc["retired", "Realized"], 0)
        self.assertTrue(by_player.loc["s23", "Total"] > by_player.loc["s23", "Realized"] > 0)
        self.assertEqual(teams.set_index("Team").loc["Ann", "Picks"], 2)
        capital = Capital(outlook, [draft], 2, 2, {self.p2: 1})
        summaries, details = trade_report(TRADE, 2023, LABELS, outlook, pick_results([draft]), capital, [])
        self.assertEqual(details[0]["Points"], 21 * (4 + 6 + 3))
        self.assertIn("s23", details[1]["Asset"])
        self.assertEqual(details[1]["Points"], 43 * 9)
        self.assertEqual(details[2]["Realized"], 0)
        self.assertGreater(details[2]["Potential"], 0)
        self.assertAlmostEqual(summaries[0]["Net total"], -summaries[1]["Net total"])
        self.assertAlmostEqual(summaries[0]["Net total"],
                               summaries[0]["Net realized"] + summaries[0]["Net potential"])
        data = data._replace(current_weeks=(1, 2, 4))
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        self.assertEqual(player_return(outlook, "s1", 2025, 3)["Points"], 21)
        self.assertEqual(cutoff_week({"leg": 1, "created": 1735689600000},
                                     [{"week": 1, "date": "2025-09-01"}]), 0)

    def test_sleeper_renewal_chain_and_duplicate_transactions(self):
        with patch("league_history.get_league", return_value=(OLD, ROSTERS, USERS)), \
                patch("league_history.records", side_effect=records):
            seasons = league_seasons(LEAGUE, ROSTERS, USERS)
            drafts = load_drafts(seasons)
            self.assertEqual(pick_results(drafts)[Pick(2024, 1, 2)], ["s23"])
            self.assertEqual(load_trades("new"), [TRADE])

    def test_unresolved_pick_is_not_scored_as_a_zero_in_a_three_team_trade(self):
        trade = {**TRADE, "roster_ids": [1, 2, 3], "adds": {"old": 3}, "drops": {"old": 1},
                 "draft_picks": [{**TRANSFER, "season": "2024", "previous_owner_id": 3}]}
        sides, assets = trade_report(trade, 2023, LABELS, self.outlook, {}, None, [])
        self.assertEqual(assets[1]["Sender"], 3)
        self.assertEqual(assets[1]["Receiver"], 1)
        self.assertIsNone(assets[1]["Total"])
        self.assertTrue(all(row["Net total"] is None for row in sides))


class HistoryPageTests(unittest.TestCase):
    def test_new_pages_and_applying_a_suggestion(self):
        players, data = steady_league()
        with (
            patch("season_data.get_league", return_value=(LEAGUE, ROSTERS, USERS)),
            patch("league_history.get_league", return_value=(OLD, ROSTERS, USERS)),
            patch("league_history.records", side_effect=records),
            patch("season_data.get_players", return_value=players),
            patch("season_data.get_schedule", return_value=[]),
            patch("dynasty_data.load_dynasty_data", return_value=data),
        ):
            app = AppTest.from_file("main.py", default_timeout=30)
            app.switch_page("app_pages/13_Draft_History.py").run()
            self.assertFalse(app.exception)
            self.assertCountEqual(app.dataframe[1].value["Asset"], ["s23", "s2", "retired"])
            app.switch_page("app_pages/14_Trade_History.py").run()
            self.assertFalse(app.exception)
            self.assertEqual(len(app.dataframe[0].value), 2)
            self.assertIn("s23", app.dataframe[1].value.iloc[1]["Asset"])
            app.selectbox[0].select(1).run()
            app.selectbox[1].select(2).run()
            self.assertEqual(app.dataframe[0].value["Team"].tolist(), ["Bo"])
            self.assertEqual(app.dataframe[1].value.iloc[0]["Points"], 21 * (4 + 3))
            app.switch_page("app_pages/9_Contention_Windows.py").run()
            self.assertFalse(app.exception)
            ownership = app.dataframe[3].value.set_index("Pick (original team)")
            self.assertEqual(ownership.loc["2026 R1 (Bo)", "Owner"], "Ann")
            app.switch_page("app_pages/10_Trade_Evaluator.py").run()
            self.assertFalse(app.exception)
            self.assertIn("2026 R1 (Bo)", app.multiselect[0].options)
            self.assertNotIn("2026 R1 (Bo)", app.multiselect[1].options)
            app.multiselect[1].set_value(["s22"]).run()
            self.assertFalse(app.exception)
            button = next(item for item in app.button if "R1 (" in item.label)
            button.click().run()
            self.assertFalse(app.exception)
            self.assertTrue(any(key.startswith("pick:") for key in app.multiselect[0].value))
            self.assertIn("s22", app.multiselect[1].value)
