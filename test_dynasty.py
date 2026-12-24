import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dynasty import DraftProfile, Trend, age_factor, draft_profiles, dynasty_rankings, fit_retention, position_development
from dynasty_data import HISTORY_YEARS, get_draft_profiles, past_history


class DynastyTests(unittest.TestCase):
    def setUp(self):
        get_draft_profiles.clear()
        past_history.clear()

    def test_only_current_nfl_players_and_league_positions_are_valued(self):
        players = {
            pid: {"name": pid, "team": "LV", "positions": ["LB"], **detail}
            for pid, detail in {
                "dual": {"positions": ["LB", "WR"]}, "injured": {"injury": "IR"},
                "retired": {"status": "Retired"}, "inactive": {"active": False},
                "unsigned": {"team": "", "active": True}, "cut": {"status": "Released"},
                "stale": {"active": True, "status": "Free Agent"},
                "outside": {"positions": ["K"]}, "unknown": {"positions": []},
            }.items()
        }
        week = {pid: 100 for pid in players}
        week.update(dual=8, injured=5)
        rankings, trends, aging = dynasty_rankings(
            players, [{"roster_id": 1, "players": list(players)}], ["LB", "BN"], {},
            [week, {"dual": 0}, {"dual": -2}], [], [],
        )
        table = rankings.set_index("Player")
        self.assertEqual(set(table.index), {"dual", "injured"})
        self.assertEqual(set(trends), {"LB"})
        self.assertEqual(set(aging), {"LB"})
        self.assertEqual(table.loc["dual", "Pos"], "LB")
        self.assertEqual(table.loc["dual", "GP"], 2)
        self.assertEqual(table.loc["dual", "Weighted Pts/G"], 3)
        self.assertEqual(table.loc["dual", "Pos benchmark"], 3)

    def test_longer_history_can_win_and_excludes_scores_beyond_the_best_window(self):
        players = {"p": {"name": "p", "team": "TEN", "positions": ["QB"]}}
        # Only the three-year window predicts 10 exactly from (4 + 4 + 4 + 28) / 4.
        rankings, trends, _ = dynasty_rankings(
            players, [{"roster_id": 1, "players": ["p"]}], ["QB"], {},
            [{"p": 4}, {"p": 0}, {"p": 10}], [{"p": 4}], [{"p": 4}], [{"p": 28}], [{"p": 1}],
        )
        self.assertEqual(trends["QB"], Trend(3, 1, 1, 0))
        self.assertEqual(rankings.iloc[0]["GP"], 5)
        self.assertEqual(rankings.iloc[0]["Weighted Pts/G"], 10)
        self.assertEqual(rankings.iloc[0]["Dynasty value"], 62.5)

    def test_empty_current_season_and_aging_out_do_not_reset_veterans_to_rookies(self):
        players = {pid: {"name": pid, "team": "LV", "positions": ["QB"]} for pid in ("starter", "backup")}
        profiles = {"backup": DraftProfile(1, 34, 2014)}
        rosters = [{"roster_id": 1, "players": list(players)}]
        past = [[{"starter": 20, "backup": 2}] * 12, [{"starter": 18, "backup": 3}] * 12]
        before, trends, _ = dynasty_rankings(players, rosters, ["QB"], profiles, [], *past)
        self.assertEqual(trends["QB"].years, 0)
        self.assertEqual(before.set_index("Player").loc["starter", "GP"], 12)
        after, *_ = dynasty_rankings(players, rosters, ["QB"], profiles, [{"starter": 20}] * 5, *past)
        self.assertEqual(after["Player"].tolist(), ["starter", "backup"])
        self.assertEqual(after["Dynasty value"].tolist(), [62.5, 11.11])

    def test_benchmark_and_waivers_use_dedicated_slots_and_include_benchmark_ties(self):
        players = {pid: {"name": pid, "team": "LV", "positions": ["WR"]} for pid in ("one", "two", "free")}
        rosters = [{"roster_id": 1, "players": ["one", "two"]}]
        for week in ({"one": 20, "two": 5, "free": 10}, {"free": 10, "two": 5, "one": 20}):
            table, _, model = dynasty_rankings(
                players, rosters, ["WR", "WR", "FLEX"], {}, [week, {"two": 5}]
            )
            # The last starter and a waiver player tied on points, but not games.
            self.assertEqual(table["Pos benchmark"].tolist(), [10, 10, 10])
            self.assertEqual(model["WR"]["replacement"], 0.25)

    def test_age_changes_regress_toward_the_fitted_mean(self):
        curve = {"base": 0.1, "slope": 0, "ages": (22, 33), "persistence": 0.5}
        # Yearly levels follow 1, 1.1, 1.15, 1.175 ... rather than growing by 0.1 forever.
        weights = [0.5**year for year in range(11)]
        expected = sum(w * (1.2 - 0.2 * w) for w in weights) / sum(weights)
        self.assertAlmostEqual(age_factor(curve, 0.5, 23), expected)

    def test_development_starts_at_draft_and_excludes_incomplete_cohorts(self):
        players = {
            pid: {"positions": [pos], "team": "", "active": False}
            for pid, pos in [("early", "WR"), ("late", "WR"), ("never", "WR"), ("new", "WR"),
                             ("other", "K"), ("veteran", "WR"), ("undrafted", "WR")]
        }
        profiles = {pid: DraftProfile(42, 27, 2022) for pid in players if pid != "veteran"}
        profiles["new"] = DraftProfile(1, 22, 2025)
        profiles["undrafted"] = DraftProfile(None, 25, 2022)
        history = {
            2022: [{"early": 11, "veteran": 10, "other": 40}],
            2023: [{"early": 11, "veteran": 10, "late": 2}],
            2024: [{"late": 10, "veteran": 10}],
            2025: [{"new": 20, "late": 10, "veteran": 10}],
        }
        report = position_development(players, ["FLEX", "BN"], 1, profiles, history)
        self.assertEqual(report["Position"].tolist(), ["WR"])
        row = report.iloc[0]
        self.assertEqual(row["Drafted"], 3)
        self.assertEqual([row[f"Year {year}"] for year in range(1, 5)], [1, 0, 1, 0])
        self.assertEqual(row["No breakout"], 1)
        self.assertEqual(row["Median breakout year"], 2)
        self.assertEqual(row["Year 2+ among breakouts"], 0.5)
        history[2023] = [{"other": 5}]
        self.assertTrue(position_development(players, ["WR"], 1, profiles, history).empty)
        history[2023] = []
        self.assertTrue(position_development(players, ["WR"], 1, profiles, history).empty)

    def test_development_page_uses_completed_seasons_and_league_starting_depth(self):
        league = {"season": "2026", "roster_positions": ["WR", "WR"], "scoring_settings": {"rec": 1}}
        players = {pid: {"positions": ["WR"]} for pid in ("first", "second", "pick")}
        schedule = [{"week": 1, "status": "complete"}, {"week": 1, "status": "canceled"}]
        with (
            patch("season_data.get_league", return_value=(league, [{"roster_id": 1}], [])),
            patch("season_data.get_players", return_value=players),
            patch("dynasty_data.get_schedule", return_value=schedule),
            patch("dynasty_data.get_week_points", side_effect=lambda year, week, settings: {
                "first": 25, "second": 12, "pick": 15 if year == "2023" else 0,
            }) as scores,
            patch("requests.get") as get,
        ):
            get.return_value.content = b"sleeper_id,draft_ovr,age,draft_year\npick,42,25,2022\n"
            app = AppTest.from_file("app_pages/6_Position_Development.py").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value.iloc[0]["Year 2"], 1)
            self.assertNotIn("2026", [call.args[0] for call in scores.call_args_list])
            app.run()
            self.assertEqual(scores.call_count, HISTORY_YEARS)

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
        current = [{"dual": 10, "runner": 10, "receiver": 2}, {"dual": 10, "runner": 10, "receiver": 11}]
        rankings, trends, aging = dynasty_rankings(
            players, [{"roster_id": 1, "players": list(players)}], ["RB", "WR", "FLEX"], {}, current, previous, []
        )
        self.assertEqual(trends, {"RB": Trend(0, 0, 2, 0), "WR": Trend(1, 1, 2, 0.5)})
        dual = rankings.set_index("Player").loc["dual"]
        self.assertEqual(dual["Best pos"], "WR")
        self.assertEqual(dual["Weighted Pts/G"], 10.67)
        # RB: 20 / 10 over 2 games. WR: 32 / 11 over 3 games.
        self.assertEqual(dual["Dynasty value"], 48.48)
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
            b"sleeper_id,draft_pick,draft_ovr,age,draft_year\n"
            b"9493,42,177,25.6,2023\n5947,NA,NA,30,2019\nNA,1,1,24,2024\n133,1,55,32,2010\n133,2,185,40,2002\n"
        )
        self.assertEqual(profiles, {"9493": DraftProfile(177, 25, 2023), "5947": DraftProfile(None, 30, 2019)})

    def test_draft_capital_and_recent_performance_change_value(self):
        players = {
            pid: {"name": pid, "positions": ["WR"], "team": "TEN", "age": 32 if pid == "older" else 23}
            for pid in ("young", "older", "declining", "early", "late")
        }
        current = [{"young": 20, "older": 20, "declining": 1}] * 2
        previous = [{"young": 0, "older": 0, "declining": 20}]
        profiles = {"early": DraftProfile(5, 23, 2026), "late": DraftProfile(105, 23, 2026)}
        rankings, *_ = dynasty_rankings(
            players, [{"roster_id": 1, "players": list(players)}], ["FLEX", "SUPER_FLEX"], profiles, current, previous, []
        )
        rankings = rankings.set_index("Player")
        self.assertEqual(len(rankings), 5)
        self.assertEqual(rankings.loc["young", "Weighted Pts/G"], 20)
        self.assertEqual(rankings.loc["young", "GP"], 2)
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
        current = [{"qb": 5, "rb": 1, "wr": 20}, {}, {"qb": 10, "rb": 1}]
        rankings, trends, _ = dynasty_rankings(
            players, [{"roster_id": 1}], ["SUPER_FLEX"], {}, current, previous, older
        )
        # Both one and two prior years predict the QB game exactly. Prefer the shorter window.
        self.assertEqual(trends, {"QB": Trend(1, 0.5, 1, 0), "RB": Trend(0, 0, 1, 0), "WR": Trend(1, 1, 0, None)})
        table = rankings.set_index("Player")
        self.assertEqual(table["Weighted Pts/G"].to_dict(), {"qb": 10, "rb": 1, "wr": 20})
        self.assertEqual(table.loc["qb", "GP"], 3)

    def test_prior_seasons_train_before_week_one_and_new_games_can_change_the_fit(self):
        older, previous = [{"qb": 20}], [{"qb": 5}, {"qb": 10}]
        before = fit_retention([older, previous, []], {"qb": ["QB"]})
        after = fit_retention([older, previous, [{"qb": -10}, {"qb": 0}, {"qb": -10}]], {"qb": ["QB"]})
        self.assertEqual(before["QB"], Trend(1, 0.5, 1, 0, latest_lag=1))
        self.assertEqual(after["QB"], Trend(0, 0, 2, 2.5))

    def test_live_results_refit_only_after_each_game_is_final(self):
        league = {"season": "2026", "roster_positions": ["QB"], "scoring_settings": {"pass_td": 4}}
        players = {pid: {"name": pid, "team": team, "positions": ["QB"]}
                   for pid, team in [("a", "TEN"), ("b", "NYJ")]}
        schedule = [
            {"week": 1, "status": "complete", "home": "TEN", "away": "LV"},
            {"week": 2, "status": "complete", "home": "TEN", "away": "KC"},
            {"week": 2, "status": "in_progress", "home": "NYJ", "away": "BUF"},
        ]
        recent = {"a": ("KC", 10), "b": ("BUF", 1)}
        weeks = {"2024": {"a": 10}, "2025": {"a": 20, "b": 20}, "2026": {"a": 5, "b": 1}}
        with (
            patch("dynasty_data.HISTORY_YEARS", 2),
            patch("season_data.get_league", return_value=(league, [{"roster_id": 1}], [])),
            patch("season_data.get_players", return_value=players),
            patch("dynasty_data.get_schedule", side_effect=lambda year: schedule if year == "2026" else schedule[:1]),
            patch("dynasty_data.get_week_points", side_effect=lambda year, week, settings: weeks[year]),
            patch("dynasty_data.get_recent_matchup_points", return_value=recent),
            patch("requests.get") as get,
        ):
            get.return_value.content = b"sleeper_id,draft_ovr,age,draft_year\na,40,21,2026\n"
            app = AppTest.from_file("app_pages/5_Dynasty_Values.py").run()
            self.assertEqual(app.dataframe[2].value.iloc[0]["Annual weight"], "50%")
            self.assertEqual(app.dataframe[0].value.set_index("Player").loc["b", "GP"], 2)
            schedule[-1]["status"] = "complete"
            app.run()
            self.assertEqual(app.dataframe[2].value.iloc[0]["Prior years"], 0)
            self.assertEqual(app.dataframe[0].value.set_index("Player").loc["b", "Weighted Pts/G"], 1)

    def test_dynasty_adds_match_overall_values_and_eligibility_before_week_one(self):
        league = {
            "season": "2026", "scoring_settings": {"rec": 1},
            "roster_positions": ["WR", "WR", "FLEX", "SUPER_FLEX", "LB", "IDP_FLEX", "K", "BN"],
        }
        rosters = [
            {"roster_id": 1, "players": ["owned"], "reserve": ["ir"]},
            {"roster_id": 2, "starters": ["starting"], "taxi": ["taxi"]},
        ]
        players = {
            pid: {"name": pid, "positions": ["WR"], "team": "LV"}
            for pid in ("owned", "ir", "starting", "taxi", "rookie", "veteran", "unsigned", "unrated")
        }
        players["unsigned"]["team"] = ""
        players["rookie"]["injury"] = "Out"
        players["edge"] = {"name": "edge", "positions": ["DL", "LB"], "team": "TEN"}
        players["qb"] = {"name": "qb", "positions": ["QB"], "team": "NYJ"}
        profiles = {
            pid: DraftProfile(pick, 22, 2026)
            for pick, pid in enumerate(("owned", "ir", "starting", "taxi", "unsigned", "rookie", "qb", "edge"), 1)
        }
        past = {2025: [{"owned": 20, "veteran": 10}] * 8}
        with (
            patch("season_data.get_league", return_value=(league, rosters, [])),
            patch("season_data.get_players", return_value=players),
            patch("dynasty_data.get_draft_profiles", return_value=profiles),
            patch("dynasty_data.get_schedule", return_value=[{"week": 1, "status": "scheduled"}]),
            patch("dynasty_data.historical_seasons", return_value=past),
        ):
            values = AppTest.from_file("app_pages/5_Dynasty_Values.py").run().dataframe[0].value.set_index("Player")
            app = AppTest.from_file("app_pages/7_Dynasty_Free_Agent_Adds.py").run()
            self.assertFalse(app.exception)
            self.assertEqual([item.value for item in app.subheader], [
                "WR", "Flex (RB/WR/TE)", "Superflex (QB/RB/WR/TE)", "LB", "IDP Flex (DL/LB/DB)", "K",
            ])
            self.assertIn("No free agents", app.info[0].value)
            self.assertEqual([table.value["Player"].tolist() for table in app.dataframe], [
                ["rookie", "veteran"], ["rookie", "veteran"], ["qb", "rookie", "veteran"], ["edge"], ["edge"],
            ])
            wr = app.dataframe[0].value.set_index("Player")
            self.assertEqual(wr.loc["rookie", "Injury"], "Out")
            for pid in wr.index:
                self.assertEqual(wr.loc[pid, "Overall rank"], values.loc[pid, "Rank"])
                for column in ("Tier", "Dynasty value"):
                    self.assertEqual(wr.loc[pid, column], values.loc[pid, column])
            app.number_input[0].set_value(1).run()
            self.assertEqual([table.value["Player"].tolist() for table in app.dataframe],
                             [["rookie"], ["rookie"], ["qb"], ["edge"], ["edge"]])
            rosters[0]["players"].extend(["rookie", "veteran", "edge", "qb"])
            app.run()
            self.assertFalse(app.dataframe)
            self.assertIn("No free agents", app.info[0].value)

    def test_filters_intersect_without_changing_global_ranks(self):
        players = {
            pid: {"name": pid, "positions": ["DL", "LB"], "team": team, "age": 26}
            for pid, team in [("starter", "TEN"), ("rookie", "LV"), ("injured", "TEN"), ("free", "LV")]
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
            patch("dynasty_data.get_schedule", side_effect=lambda year: schedule if year == "2026" else schedule[:1]),
            patch("dynasty_data.get_recent_matchup_points", return_value=recent) as latest,
            patch("dynasty_data.get_week_points", return_value={"starter": 15, "free": 10}) as scores,
            patch("requests.get") as get,
        ):
            get.return_value.content = b"sleeper_id,draft_ovr,age,draft_year\nrookie,40,21,2026\n"
            app = AppTest.from_file("app_pages/5_Dynasty_Values.py").run()
            self.assertFalse(app.exception)
            latest.assert_called_once_with("2026", 1, league["scoring_settings"])
            self.assertEqual([call.args[:2] for call in scores.call_args_list],
                             [(str(2026 - year), 1) for year in range(1, HISTORY_YEARS + 1)])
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
