import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from dynasty import DraftProfile, draft_capital
from dynasty_data import DynastyData, load_dynasty_data
from outlook import Outlook, contention, evaluate_trade, fit_model, power_rankings, season_shares, select_model
from returns import player_return
from trends import season_trends


SEASON = 2025
HISTORY = range(SEASON - 1, SEASON - 7, -1)
STEADY = [f"s{i}" for i in range(24)]
DRAFTED = [f"r{i}" for i in range(24)]


def steady_league(current_games=3, remaining=2, faders=False):
    """Veterans score the same every week of every season. Draft picks score in proportion to capital."""
    players = {pid: {"name": pid, "positions": ["RB"], "team": "LV", "age": 22 + i % 10} for i, pid in enumerate(STEADY)}
    profiles = {}
    weekly = {pid: 20 + i for i, pid in enumerate(STEADY)}
    for i, pid in enumerate(DRAFTED):
        year = SEASON - 6 + i % 5
        profiles[pid] = DraftProfile(1 + 7 * i, 21 + i % 3, year)
        players[pid] = {"name": pid, "positions": ["RB"], "team": "LV", "age": 21 + i % 3 + SEASON - year}
    players["rookie"] = {"name": "rookie", "positions": ["RB"], "team": "LV", "age": 21}
    profiles["rookie"] = DraftProfile(10, 21, SEASON)
    players["retired"] = {"name": "retired", "positions": ["RB"], "team": "", "age": 30}
    weekly["retired"] = 15

    def season(year, weeks):
        scores = [dict(weekly) for _ in range(weeks)]
        for pid in DRAFTED:
            if year >= profiles[pid].year:
                for week in scores:
                    week[pid] = 10 * draft_capital(profiles[pid].pick)
        if faders:
            for i in range(25):
                # Each fader produces once, then never again.
                if year == SEASON - 6 + i % 3:
                    for week in scores:
                        week[f"f{i}"] = 5 + i % 4
        return scores

    if faders:
        for i in range(25):
            players[f"f{i}"] = {"name": f"f{i}", "positions": ["RB"], "team": "LV", "age": 24 + i % 5}
    history = {year: season(year, 6) for year in HISTORY}
    current = season(SEASON, current_games)
    return players, DynastyData(SEASON, current, history, profiles, remaining)


class ModelTests(unittest.TestCase):
    def test_held_out_seasons_choose_age_terms_and_recover_exact_relationships(self):
        flat = [(year, (share, 2 * share), age, 0.5 + 0.8 * share)
                for year in range(2018, 2024) for share, age in zip((0.2, 0.5, 0.9, 1.3), (22, 25, 28, 31))]
        model = select_model(flat)
        self.assertEqual((model.leads, model.degree), (1, 0))  # Collinear per-game rate and useless age drop out.
        self.assertAlmostEqual(model.predict((1.0, 2.0), 40), 1.3)

        curve = [(year, (share,), age, share - 0.01 * (age - 27) ** 2)
                 for year in range(2018, 2024) for share in (0.4, 1.0) for age in (23, 25, 27, 29, 31)]
        model = select_model(curve)
        self.assertEqual(model.degree, 2)
        self.assertAlmostEqual(model.predict((1.0,), 29), 0.96)
        # Beyond observed ages, the age effect holds at the edge.
        self.assertAlmostEqual(model.predict((1.0,), 40), model.predict((1.0,), 31))
        self.assertIsNone(fit_model([((1.0,), 25, 1.0)] * 19))
        self.assertIsNone(select_model(curve[:19]))

    def test_starter_range_includes_ties_and_skips_zero_score_games(self):
        weeks = [{"a": 10, "b": 10, "c": 5, "d": 10}, {"a": 10, "b": 10, "c": 5, "d": 0},
                 {"a": 10, "c": 5}, {"c": 5}]
        games, shares, rates, starters = season_shares(weeks, {pid: ["RB"] for pid in "abcd"}, {"RB": 2})
        self.assertEqual(games, {"a": 3, "b": 2, "c": 4, "d": 1})
        self.assertEqual(starters["RB"], {"a", "b", "c"})  # b and c tie for second at 20.
        self.assertAlmostEqual(shares["RB"]["a"], 30 / (70 / 3))
        self.assertAlmostEqual(rates["RB"]["c"], 5 / (25 / 3))


class OutlookTests(unittest.TestCase):
    def test_season_ppg_never_bridges_calendar_gaps_or_counts_zero_point_games(self):
        data = DynastyData(2025, [{"x": 4, "y": 7}, {"x": 0}], {
            2024: [{"x": 10}, {"x": -4}], 2022: [{"x": 30, "y": 8}],
        }, {}, 2)
        trend = season_trends(data, ["x", "y"])
        self.assertEqual(trend.loc["x", "Season PPG"], [30, None, 3, 4])
        self.assertEqual(trend.loc["x", "PPG change"], 1)
        self.assertTrue(pd.isna(trend.loc["y", "PPG change"]))

    def test_missing_position_season_is_not_a_failed_cohort(self):
        players, data = steady_league()
        data.history[2022] = [{"other": 15}] * 4
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        self.assertNotIn(2021, outlook.retention("RB", by_season=True)["Season"].tolist())
        self.assertFalse(any(row[0] == 2021 for row in outlook.examples("veteran", "RB", 0, 1)))

    def test_in_progress_week_is_not_an_extra_game_or_a_complete_week(self):
        schedule = [{"week": w, "status": "complete", "home": "LV", "away": "TEN"} for w in (1, 2, 3)]
        schedule.extend([{"week": 3, "status": "scheduled"}, {"week": 3, "status": "canceled"}])
        with (
            patch("dynasty_data.get_schedule", return_value=schedule),
            patch("dynasty_data.get_draft_profiles", return_value={}),
            patch("dynasty_data.historical_seasons", return_value={}),
            patch("dynasty_data.get_week_points", return_value={"x": 10}),
            patch("dynasty_data.get_recent_matchup_points", return_value={"x": ("TEN", 10)}),
        ):
            data = load_dynasty_data({"season": "2025", "scoring_settings": {}})
        players = {"x": {"name": "X", "positions": ["RB"], "team": "LV"}}
        outlook = Outlook(players, ["RB"], 1, data, {"RB": 1})
        self.assertEqual(outlook.known("x")[2025][0], 3)
        self.assertEqual(player_return(outlook, "x", 2025)["Realized"], 75)

    def outlook(self, **options):
        players, data = steady_league(**options)
        return Outlook(players, ["RB"], 2, data, {"RB": 0.5})

    def test_unchanged_league_projects_unchanged_production(self):
        outlook = self.outlook(remaining=5)
        self.assertEqual(outlook.targets, list(range(SEASON + 1, SEASON + 6)))
        top = 20 + 23 + 20 + 22
        projection = outlook.project("s23")
        # Six seasons of history: five-season-ahead examples exist from the latest full season, six don't.
        self.assertEqual(list(projection), outlook.targets[:4])
        for result in projection.values():
            self.assertAlmostEqual(result.share, 43 / (top / 2))
            self.assertAlmostEqual(result.value, 100 * 0.5 * 43 / (top / 2))
            self.assertAlmostEqual(result.chance, 1)
        # A rookie is matched to past draft classes by capital: production scaled exactly with it.
        rookie = outlook.project("rookie")[SEASON + 1]
        # Season totals are kept to the cent.
        self.assertAlmostEqual(rookie.share, 10 * draft_capital(10) / (top / 2), places=4)
        self.assertEqual(outlook.state("rookie")[:3], ("rookie", SEASON - 1, 0))
        # With too few weeks left for 4 games, his rookie season is settled as non-producing. Every
        # past draft pick produced as a rookie, so there's nothing comparable to project from.
        settled = self.outlook(remaining=3)
        self.assertEqual(settled.state("rookie")[:3], ("rookie", SEASON - 1, 1))
        self.assertEqual(settled.project("rookie"), {})
        self.assertEqual(outlook.project("retired"), {})
        self.assertNotIn("retired", outlook.pool)

    def test_in_progress_season_counts_once_its_outcome_is_settled(self):
        self.assertEqual(self.outlook(current_games=3, remaining=2).state("s5")[:3], ("veteran", SEASON - 1, 0))
        self.assertEqual(self.outlook(current_games=4, remaining=2).state("s5")[:3], ("veteran", SEASON, 0))
        # Three games with no chance of a fourth: the season settles as non-producing.
        settled = self.outlook(current_games=3, remaining=0)
        self.assertEqual(settled.state("s5")[:3], ("veteran", SEASON - 1, 1))
        # No past player missed a season, so there's no evidence to project from.
        self.assertEqual(settled.project("s5"), {})
        # A finished season trains models and moves projections a year ahead.
        self.assertEqual(settled.targets[0], SEASON + 1)
        self.assertIn(SEASON, settled.games)

    def test_players_who_missed_seasons_are_compared_with_others_who_did(self):
        players, data = steady_league(current_games=0, remaining=0, faders=True)
        data = data._replace(current=[])
        players["comeback"] = {"name": "comeback", "positions": ["RB"], "team": "LV", "age": 26}
        for week in data.history[SEASON - 3]:
            week["comeback"] = 8
        # Scoreless appearances aren't games played.
        for week in data.history[SEASON - 2]:
            week["comeback"] = 0
        outlook = Outlook(players, ["RB"], 2, data, {"RB": 1})
        self.assertEqual(outlook.targets[0], SEASON)
        self.assertEqual(outlook.state("comeback")[:3], ("veteran", SEASON - 3, 2))
        # All 25 past players who missed two seasons after producing stayed out. Too few missed more.
        projection = outlook.project("comeback")
        self.assertEqual(list(projection), [SEASON])
        self.assertAlmostEqual(projection[SEASON].share, 0)
        self.assertAlmostEqual(projection[SEASON].chance, 0)
        self.assertGreater(outlook.project("s0")[SEASON].share, 0.3)


class FakeOutlook:
    def __init__(self, projections, positions):
        self.projections, self.positions = projections, positions
        self.targets = [2026, 2027]

    def project(self, pid):
        return self.projections.get(pid, {})


def projected(*values):
    from outlook import Projection
    return {year: Projection(value, value / 100, 1.0, "RB") for year, value in zip((2026, 2027), values)}


class TeamTests(unittest.TestCase):
    slots = ["RB", "FLEX", "BN"]
    rankings = pd.DataFrame(
        {
            "Player": ["Old", "Young", "Wide", "Bench"],
            "Pos": ["RB", "RB", "WR", "RB"],
            "Best pos": ["RB", "RB", "WR", "RB"],
            "Dynasty value": [30.0, 20.0, 10.0, 5.0],
            "Age": [31, 22, 25, None],
        },
        index=["old", "young", "wide", "bench"],
    )
    rosters = [{"roster_id": 1, "players": ["old", "bench"]}, {"roster_id": 2, "players": ["young"], "taxi": ["wide"]}]

    def test_power_rankings_value_the_best_starting_lineup(self):
        table, lineups = power_rankings(self.rosters, self.slots, self.rankings)
        rows = table.set_index("Roster")
        self.assertEqual(table["Roster"].tolist(), [1, 2])
        self.assertEqual(rows.loc[1, "Starting value"], 35)
        self.assertEqual(rows.loc[1, "Bench value"], 0)
        self.assertEqual(rows.loc[1, "Starter age"], 31)  # Unknown ages are left out.
        self.assertEqual(rows.loc[2, "Starter age"], round((20 * 22 + 10 * 25) / 30, 1))
        self.assertEqual((rows.loc[2, "RB"], rows.loc[2, "WR"]), (20, 10))
        self.assertEqual(lineups[2], ["young", "wide"])

    def test_future_lineups_are_reoptimized_and_trades_report_both_sides(self):
        outlook = FakeOutlook(
            {"old": projected(25, 2), "young": projected(15, 18), "wide": projected(5, 6), "bench": projected(4, 4)},
            {"old": ["RB"], "young": ["RB"], "wide": ["WR"], "bench": ["RB"]},
        )
        table, years, _ = contention(self.rosters, self.slots, outlook)
        self.assertEqual(years, [2026, 2027])
        self.assertEqual(table.set_index("Roster").loc[1].tolist(), [29, 6])

        results, _ = evaluate_trade(self.rosters, self.slots, self.rankings, outlook, 1, 2, ["old"], ["young"])
        changes = results.set_index(["Roster", "Season"])["Change"]
        self.assertEqual(changes[(1, "Now")], -10)
        self.assertEqual(changes[(2, "Now")], 10)
        self.assertEqual(changes[(1, "2027")], 16)
        self.assertEqual(changes[(2, "2027")], -16)
        with self.assertRaises(ValueError):
            evaluate_trade(self.rosters, self.slots, self.rankings, outlook, 1, 2, ["young"], [])


class PageTests(unittest.TestCase):
    def run_pages(self, test):
        players, data = steady_league()
        players.update({f"w{i}": {"name": f"w{i}", "positions": ["WR"], "team": "TEN", "age": 25} for i in range(3)})
        league = {"season": str(SEASON), "roster_positions": ["RB", "WR", "FLEX", "K", "BN"], "scoring_settings": {}}
        rosters = [
            {"roster_id": 1, "owner_id": "a", "players": ["s23", "s1", "r0", "w0"]},
            {"roster_id": 2, "owner_id": "b", "players": ["s22", "s2", "rookie"], "taxi": ["w1"]},
        ]
        users = [{"user_id": "a", "display_name": "Ann"}, {"user_id": "b", "display_name": "Bo"}]
        with (
            patch("season_data.get_league", return_value=(league, rosters, users)),
            patch("season_data.get_players", return_value=players),
            patch("dynasty_data.load_dynasty_data", return_value=data),
        ):
            test(data)

    def test_insight_pages_render_league_positions_and_respond_to_choices(self):
        def check(data):
            app = AppTest.from_file("app_pages/8_Team_Power_Rankings.py", default_timeout=60).run()
            self.assertFalse(app.exception)
            table = app.dataframe[0].value
            self.assertCountEqual(table["Team"], ["Ann", "Bo"])
            self.assertTrue(table["Starting value"].is_monotonic_decreasing)
            self.assertNotIn("K", table)  # No kickers are rostered or valued.
            self.assertEqual(len(app.expander), 2)

            app = AppTest.from_file("app_pages/9_Contention_Windows.py", default_timeout=60).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value["Peak season"].tolist(), [str(SEASON + 1)] * 2)
            self.assertEqual(app.dataframe[2].value["Position"].tolist(), ["RB", "WR"])

            app = AppTest.from_file("app_pages/10_Trade_Evaluator.py", default_timeout=60).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.info[0].value, "Select players to compare.")
            app.multiselect[0].set_value(["s23"]).run()
            first, second = (frame.value.set_index("Season") for frame in app.dataframe[:2])
            self.assertLess(first.loc["Now", "Change"], 0)
            self.assertGreaterEqual(second.loc["Now", "Change"], 0)
            self.assertEqual(app.dataframe[2].value.iloc[0]["To"], "Bo")
            # New final scores change values and their order; the trade being built stays selected.
            data.current.append({"s1": 60, "r0": 30})
            app.run()
            self.assertEqual(app.multiselect[0].value, ["s23"])
            self.assertFalse(app.info)

            app = AppTest.from_file("app_pages/11_Buy_Low_Sell_High.py", default_timeout=60).run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[-1].value["Position"].tolist(), ["RB"])
            app.selectbox[0].select(1).run()
            self.assertFalse(app.exception)

            app = AppTest.from_file("app_pages/12_Career_Longevity.py", default_timeout=60).run()
            self.assertFalse(app.exception)
            rates = app.dataframe[0].value
            self.assertEqual(rates["Produced again"].max(), 1)
            app.selectbox[1].select(2).run()
            # Only Bo's players with comparable history; his rookie can no longer reach 4 games.
            self.assertCountEqual(app.dataframe[1].value["Player"], ["s22", "s2"])
            app.selectbox[0].select("WR").run()
            self.assertFalse(app.dataframe)
            self.assertIn("No rostered players", app.info[-1].value)

        self.run_pages(check)

    def test_navigation_groups_insights_in_their_own_section(self):
        def check(_):
            app = AppTest.from_file("main.py", default_timeout=60)
            app.switch_page("app_pages/10_Trade_Evaluator.py").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.title[0].value, "Trade Evaluator")

        self.run_pages(check)
        with open("main.py") as source:
            router = source.read()
        self.assertLess(router.index('"Dynasty Insights"'), router.index("8_Team_Power_Rankings"))
        self.assertLess(router.index("7_Dynasty_Free_Agent_Adds"), router.index('"Dynasty Insights"'))


if __name__ == "__main__":
    unittest.main()
