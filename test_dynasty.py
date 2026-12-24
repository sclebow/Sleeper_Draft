import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dynasty import draft_profiles, dynasty_rankings, fit_retention


class DynastyTests(unittest.TestCase):
    def test_frequent_top_five_replacements_reduce_value_across_positions(self):
        players, scores = {}, {}
        rosters = [{"roster_id": i + 1, "players": []} for i in range(12)]
        for position in ("K", "DB", "QB"):
            for i in range(20):
                pid = f"{position}{i}"
                players[pid] = {"name": pid, "positions": [position], "team": "TEN"}
                scores[pid] = 10 - i / 10
                if i < 12:
                    rosters[i]["players"].append(pid)
        # Same production everywhere. Only QB has all the leading scorers locked up.
        for i in (1, 3):
            rosters[i]["players"] = [f"QB{i}"]
        rankings, _, model = dynasty_rankings(
            players, rosters, ["K", "IDP_FLEX", "SUPER_FLEX"], {}, [scores] * 15, [], []
        )
        table = rankings.set_index("Player")
        for pos in ("K", "DB"):
            self.assertEqual(model[pos]["top_five_rate"], 1)
            self.assertAlmostEqual(model[pos]["weekly_level"], 0.99)
            self.assertLess(table.loc[f"{pos}0", "Dynasty value"], 5)
            self.assertEqual(table.loc[f"{pos}0", "Tier"], "5 - Fringe")
        self.assertEqual(model["QB"]["top_five_rate"], 0)
        self.assertGreater(table.loc["QB0", "Dynasty value"], 30)

        # Picking up the two leading options restores the same scarcity as QB.
        for i in (1, 3):
            rosters[i]["players"].extend([f"K{i}", f"DB{i}"])
        updated, _, _ = dynasty_rankings(players, rosters, ["K", "IDP_FLEX", "SUPER_FLEX"], {}, [scores] * 15, [], [])
        self.assertEqual(updated.set_index("Player").loc["K0", "Dynasty value"], table.loc["QB0", "Dynasty value"])

    def test_only_available_replacements_count_and_best_position_includes_scarcity(self):
        players = {
            pid: {"name": pid, "positions": ["DL"], "team": "LV"}
            for pid in ("reserve", "taxi", "out", "inactive", "unsigned", "free")
        }
        players["dual"] = {"name": "dual", "positions": ["DL", "LB"], "team": "LV"}
        players["out"]["injury"] = "Out"
        players["inactive"]["active"] = False
        players["unsigned"]["team"] = ""
        rosters = [{"roster_id": 1, "players": ["dual"], "reserve": ["reserve"], "taxi": ["taxi"]}]
        week = dict.fromkeys(players, 10)
        current = [week, {**week, "free": 1}]
        rankings, _, model = dynasty_rankings(players, rosters, ["IDP_FLEX"], {}, current, [], [])
        self.assertEqual(model["DL"]["top_five_rate"], 0.5)
        self.assertAlmostEqual(model["DL"]["replacement"], 0.55)
        table = rankings.set_index("Player")
        self.assertEqual(table.loc["dual", "Best pos"], "LB")
        self.assertEqual(table.loc["dual", "Dynasty value"], 40)
        self.assertEqual(table.loc["reserve", "Waiver discount"], 0.775)
        self.assertEqual(table.loc["reserve", "Dynasty value"], 9)

    def test_position_leaders_have_equal_value_despite_different_scoring_scales(self):
        players = {
            pid: {"name": pid, "positions": [pos], "team": "TEN"}
            for pid, pos in [("qb", "QB"), ("other", "QB"), ("k", "K")]
        }
        history = [{"qb": 30, "other": 15, "k": 8}] * 12
        rosters = [{"roster_id": 1, "players": list(players)}]
        rankings, *_ = dynasty_rankings(players, rosters, ["QB", "K"], {}, history, [], [])
        table = rankings.set_index("Player")
        self.assertEqual(table["Dynasty value"].to_dict(), {"qb": 80, "k": 80, "other": 40})
        self.assertEqual(table["Pos benchmark"].to_dict(), {"qb": 30, "other": 30, "k": 8})

    def test_dual_position_uses_best_peer_group_regardless_of_order_or_flex_slots(self):
        players = {
            "lb": {"name": "lb", "positions": ["LB"], "team": "TEN"},
            "dl": {"name": "dl", "positions": ["DL"], "team": "TEN"},
        }
        history = [{"lb": 20, "dl": 8, "dual": 10}] * 12
        for positions, slots in [
            (["LB", "DL"], ["LB", "DL"]),
            (["DL", "LB"], ["IDP_FLEX"]),
            (["IDP_FLEX", "LB", "DL", "LB"], ["LB", "DL", "IDP_FLEX", "IDP_FLEX"]),
        ]:
            with self.subTest(positions=positions, slots=slots):
                players["dual"] = {"name": "dual", "positions": positions, "team": "LV"}
                rosters = [{"roster_id": 1, "players": list(players)}]
                rankings, trends, _ = dynasty_rankings(players, rosters, slots, {}, history, [], [])
                self.assertEqual(set(trends), {"DL", "LB"})
                self.assertEqual(len(rankings), 3)
                table = rankings.set_index("Player")
                self.assertEqual(table.loc["dual", "Best pos"], "DL")
                self.assertEqual(table.loc["dual", "Dynasty value"], 80)
                self.assertEqual(table.loc["dual", "Tier"], "1 - Elite")
                self.assertEqual(table.loc["dual", "GP"], 12)
                self.assertEqual(table.loc["dl", "Dynasty value"], 64)

    def test_each_position_uses_its_own_history(self):
        players = {
            "dual": {"name": "dual", "positions": ["RB", "WR"], "team": "TEN", "age": 28},
            "runner": {"name": "runner", "positions": ["RB"], "team": "LV"},
            "receiver": {"name": "receiver", "positions": ["WR"], "team": "LV"},
        }
        previous = [{"dual": 12, "runner": 50, "receiver": 20}]
        current = [{"dual": 10, "runner": 10, "receiver": 0}, {"dual": 10, "runner": 10, "receiver": 10}]
        rankings, trends, aging = dynasty_rankings(
            players, [{"roster_id": 1, "players": list(players)}], ["RB", "WR", "FLEX"], {}, current, previous, []
        )
        self.assertEqual(trends, {"RB": (0, 2), "WR": (1, 2)})
        dual = rankings.set_index("Player").loc["dual"]
        self.assertEqual(dual["Best pos"], "WR")
        self.assertEqual(dual["Weighted Pts/G"], 10.67)
        # RB: 20 / 10 over 2 games → 2 / 5. WR: 32 / 10.67 over 3 games → 3 / 6.
        self.assertEqual(dual["Dynasty value"], 50)
        # Two short seasons are too little history to estimate aging.
        self.assertEqual(dual["Age factor"], 1)
        self.assertIsNone(aging["WR"]["peak"])

    def test_fitted_age_curve_matters_only_when_players_are_scarce_and_production_persists(self):
        def history(rule):
            players = {
                "young": {"name": "young", "positions": ["RB"], "team": "LV", "age": 23},
                "old": {"name": "old", "positions": ["RB"], "team": "LV", "age": 31},
            }
            before, after = {}, {"young": 12, "old": 12}
            for i in range(24):
                pid, age = f"rb{i}", 22 + i % 11
                players[pid] = {"name": pid, "positions": ["RB"], "team": "LV", "age": age}
                before[pid] = 10 + 2 * (i % 5)
                after[pid] = rule(before[pid], age)
            return players, [after] * 4, [before] * 4

        everyone = [{"roster_id": 1, "players": ["young", "old", *(f"rb{i}" for i in range(24))]}]
        # Each season, players keep their production and gain or lose half a point per year from 27.
        players, current, previous = history(lambda points, age: points + 0.5 * (27 - age))
        rankings, _, aging = dynasty_rankings(players, everyone, ["RB"], {}, current, previous, [])
        factors = rankings.set_index("Player")["Age factor"]
        self.assertAlmostEqual(aging["RB"]["peak"], 26)
        self.assertAlmostEqual(aging["RB"]["persistence"], 1)
        self.assertEqual((aging["RB"]["samples"], aging["RB"]["replacement"]), (24, 0))
        self.assertGreater(factors["young"], 1)
        self.assertLess(factors["old"], 0.5)

        # Plenty of free agents score like starters, so future seasons carry no extra weight.
        rankings, _, aging = dynasty_rankings(players, [{"roster_id": 1}], ["RB"], {}, current, previous, [])
        self.assertEqual(aging["RB"]["replacement"], 1)
        self.assertTrue((rankings["Age factor"] == 1).all())

        # Next season's score is unrelated to this season's, so production doesn't persist.
        players, current, previous = history(lambda points, age: 20 + 0.5 * (27 - age))
        rankings, _, aging = dynasty_rankings(players, everyone, ["RB"], {}, current, previous, [])
        self.assertAlmostEqual(aging["RB"]["persistence"], 0)
        self.assertTrue((rankings["Age factor"] == 1).all())

    def test_waiver_depth_reduces_age_impact_as_more_good_players_become_available(self):
        players, previous, current = {}, {}, {}
        for i in range(24):
            pid, age = f"rb{i}", 22 + i % 11
            players[pid] = {"name": pid, "positions": ["RB"], "team": "LV", "age": age}
            previous[pid] = 10 + i % 5
            current[pid] = previous[pid] + 0.5 * (27 - age)

        # Hold production fixed and release the leading scorer, then progressively weaker options.
        ranked = sorted(players, key=current.get, reverse=True)
        rosters = [{"roster_id": i} for i in range(12)]
        levels, factors = [], []
        for available in (0, 1, 6, 12):
            rosters[0]["players"] = ranked[available:]
            rankings, _, aging = dynasty_rankings(
                players, rosters, ["RB"], {}, [current] * 4, [previous] * 4, []
            )
            levels.append(aging["RB"]["replacement"])
            factors.append(rankings.set_index("Player").loc["rb10", "Age factor"])

        self.assertEqual(levels, [0, 1 / 12, 0.5, 1])
        self.assertLess(factors[0], factors[1])
        self.assertLess(factors[1], factors[2])
        self.assertLess(factors[2], factors[3])
        self.assertEqual(factors[3], 1)

        # The same number of lower-scoring replacements should leave age more relevant.
        rosters[0]["players"] = ranked[:12]
        rankings, _, aging = dynasty_rankings(players, rosters, ["RB"], {}, [current] * 4, [previous] * 4, [])
        self.assertLess(aging["RB"]["replacement"], levels[-1])
        self.assertLess(rankings.set_index("Player").loc["rb10", "Age factor"], factors[-1])

    def test_tiers_use_displayed_values_and_keep_tied_players_together(self):
        players = {
            pid: {"name": pid, "positions": ["QB"], "team": "TEN"}
            for pid in ("elite", "tied", "core", "solid", "depth", "fringe")
        }
        # With one team and 12 games, the top scorer earns 12 / (12 + 3) = 80.
        week = {"elite": 20, "tied": 20, "core": 15, "solid": 10, "depth": 5, "fringe": 0}
        rosters = [{"roster_id": 1, "players": list(players)}]
        rankings, *_ = dynasty_rankings(players, rosters, ["QB"], {}, [week] * 12, [], [])
        self.assertEqual(rankings["Dynasty value"].tolist(), [80, 80, 60, 40, 20, 0])
        self.assertEqual(rankings["Tier"].tolist(), [
            "1 - Elite", "1 - Elite", "2 - Core", "3 - Solid", "4 - Depth", "5 - Fringe",
        ])

    def test_profiles_use_overall_pick_and_skip_ambiguous_ids(self):
        profiles = draft_profiles(
            b"sleeper_id,draft_pick,draft_ovr,age\n"
            b"9493,42,177,25.6\n5947,NA,NA,30\nNA,1,1,24\n133,1,55,32\n133,2,185,40\n"
        )
        self.assertEqual(profiles, {"9493": (177, 25), "5947": (None, 30)})

    def test_draft_capital_and_recent_performance_change_value(self):
        players = {
            pid: {"name": pid, "positions": ["WR"], "team": "TEN", "age": 32 if pid == "older" else 23}
            for pid in ("young", "older", "declining", "early", "late")
        }
        current = [{"young": 20, "older": 20, "declining": 0}] * 2
        previous = [{"young": 0, "older": 0, "declining": 20}]
        profiles = {"early": (5, 23), "late": (105, 23)}
        rankings, *_ = dynasty_rankings(
            players, [{"roster_id": 1, "players": list(players)}], ["FLEX", "SUPER_FLEX"], profiles, current, previous, []
        )
        rankings = rankings.set_index("Player")
        self.assertEqual(len(rankings), 5)
        self.assertEqual(rankings.loc["young", "Weighted Pts/G"], 20)
        self.assertEqual(rankings.loc["young", "GP"], 3)
        values = rankings["Dynasty value"]
        # Too little history to fit an age curve, so age alone doesn't separate them.
        self.assertEqual(values["young"], values["older"])
        self.assertGreater(values["young"], values["declining"])
        self.assertGreater(values["early"], values["late"])
        self.assertGreater(values["late"], 0)

    def test_learns_position_specific_decay_and_applies_it_across_seasons(self):
        players = {
            pid: {"name": pid, "positions": [pos], "team": "LV"}
            for pid, pos in [("qb", "QB"), ("rb", "RB"), ("wr", "WR")]
        }
        older = [{"qb": 10, "rb": 20, "wr": 10}]
        previous = [{"qb": 20, "rb": 20}]
        current = [{"qb": 5, "rb": 0, "wr": 20}, {}, {"qb": 10, "rb": 0}]
        rankings, trends, _ = dynasty_rankings(
            players, [{"roster_id": 1}], ["SUPER_FLEX"], {}, current, previous, older
        )
        # (5 + .5 * 20 + .25 * 10) / (1 + .5 + .25) predicts the second QB game exactly.
        self.assertEqual(trends, {"QB": (0.5, 1), "RB": (0, 1), "WR": (1, 0)})
        table = rankings.set_index("Player")
        self.assertEqual(table["Weighted Pts/G"].to_dict(), {"qb": 10, "rb": 0, "wr": 15})
        self.assertEqual(table.loc["qb", "GP"], 4)

    def test_prior_seasons_train_before_week_one_and_new_games_can_change_the_fit(self):
        older, previous = [{"qb": 20}], [{"qb": 5}, {"qb": 10}]
        before = fit_retention([older, previous, []], {"qb": ["QB"]})
        after = fit_retention([older, previous, [{"qb": 0}, {"qb": 0}]], {"qb": ["QB"]})
        self.assertEqual(before["QB"], (0.5, 1))
        self.assertEqual(after["QB"], (0, 2))

    def test_live_results_refit_only_after_each_game_is_final(self):
        league = {"season": "2026", "roster_positions": ["QB"], "scoring_settings": {"pass_td": 4}}
        players = {pid: {"name": pid, "team": team, "positions": ["QB"]}
                   for pid, team in [("a", "TEN"), ("b", "NYJ")]}
        schedule = [
            {"week": 1, "status": "complete", "home": "TEN", "away": "LV"},
            {"week": 2, "status": "complete", "home": "TEN", "away": "KC"},
            {"week": 2, "status": "in_progress", "home": "NYJ", "away": "BUF"},
        ]
        recent = {"a": ("KC", 10), "b": ("BUF", 0)}
        weeks = {"2024": {"a": 10}, "2025": {"a": 20, "b": 20}, "2026": {"a": 5, "b": 0}}
        with (
            patch("season_data.get_league", return_value=(league, [{"roster_id": 1}], [])),
            patch("season_data.get_players", return_value=players),
            patch("season_data.get_schedule", side_effect=lambda year: schedule if year == "2026" else schedule[:1]),
            patch("season_data.get_week_points", side_effect=lambda year, week, settings: weeks[year]),
            patch("season_data.get_recent_matchup_points", return_value=recent),
            patch("requests.get") as get,
        ):
            get.return_value.content = b"sleeper_id,draft_ovr,age\na,40,21\n"
            app = AppTest.from_file("pages/5_Dynasty_Values.py").run()
            self.assertEqual(app.dataframe[2].value.iloc[0]["2025"], "50%")
            self.assertEqual(app.dataframe[0].value.set_index("Player").loc["b", "GP"], 2)
            schedule[-1]["status"] = "complete"
            app.run()
            self.assertEqual(app.dataframe[2].value.iloc[0]["2025"], "0%")
            self.assertEqual(app.dataframe[0].value.set_index("Player").loc["b", "GP"], 3)

    def test_filters_intersect_without_changing_global_ranks(self):
        players = {
            pid: {"name": pid, "positions": ["DL", "LB"], "team": team, "age": 26}
            for pid, team in [("starter", "TEN"), ("rookie", "LV"), ("injured", ""), ("free", "LV")]
        }
        rosters = [
            {"roster_id": 1, "owner_id": "a", "players": ["starter"], "taxi": ["rookie"]},
            {"roster_id": 2, "reserve": ["injured"]},
        ]
        users = [{"user_id": "a", "display_name": "Coach", "metadata": {"team_name": "Wolves"}}]
        league = {"season": "2026", "roster_positions": ["IDP_FLEX"], "scoring_settings": {"tkl": 2}}
        schedule = [
            {"week": 1, "status": "complete", "home": "TEN", "away": "LV"},
            {"week": 2, "status": "in_progress", "home": "LV", "away": "TEN"},
        ]
        recent = {"starter": ("LV", 15), "free": ("TEN", 10)}
        with (
            patch("season_data.get_league", return_value=(league, rosters, users)),
            patch("season_data.get_players", return_value=players),
            patch("season_data.get_schedule", return_value=schedule),
            patch("season_data.get_recent_matchup_points", return_value=recent) as latest,
            patch("season_data.get_week_points", return_value={"starter": 15, "free": 10}) as scores,
            patch("requests.get") as get,
        ):
            get.return_value.content = b"sleeper_id,draft_ovr,age\nrookie,40,21\n"
            app = AppTest.from_file("pages/5_Dynasty_Values.py").run()
            self.assertFalse(app.exception)
            latest.assert_called_once_with("2026", 1, league["scoring_settings"])
            self.assertEqual([call.args[:2] for call in scores.call_args_list], [("2025", 1), ("2024", 1)])
            table = app.dataframe[0].value.set_index("Player")
            self.assertEqual(len(table), 4)
            self.assertEqual(table.loc["rookie", "Fantasy Team"], "Wolves (Coach)")
            self.assertEqual(table.loc["injured", "Fantasy Team"], "Roster 2")
            app.selectbox[1].select("LV").run()
            self.assertCountEqual(app.dataframe[0].value["Player"], ["free", "rookie"])
            app.multiselect[0].select(table.loc["free", "Tier"]).run()
            self.assertEqual(app.dataframe[0].value["Player"].tolist(), ["free"])
            app.multiselect[0].select(table.loc["rookie", "Tier"]).run()
            self.assertCountEqual(app.dataframe[0].value["Player"], ["free", "rookie"])
            app.selectbox[2].select("Free agents").run()
            self.assertEqual(app.dataframe[0].value["Player"].tolist(), ["free"])
            self.assertEqual(app.dataframe[0].value.iloc[0]["Rank"], table.loc["free", "Rank"])
            app.selectbox[0].select(1).run()
            self.assertTrue(app.info)
            app.selectbox[2].select("Rostered").run()
            self.assertEqual(app.dataframe[0].value["Player"].tolist(), ["rookie"])
