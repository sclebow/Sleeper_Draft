import unittest
from unittest.mock import patch

from lineup import optimal_starters, suggest_free_agents, suggest_lineup
from season_analysis import (
    best_lookbacks,
    completed_weeks,
    highlight_matchups,
    points_allowed,
    position_rankings,
    prediction_windows,
    starter_limits,
)
from top_scorers import fetch_players, week_points
from trends import lineup_history


PLAYERS = {
    "passer": {"positions": ["QB"]},
    "runner": {"positions": ["RB"]},
    "edge": {"positions": ["DL", "LB"]},
}


class PredictionTests(unittest.TestCase):
    def test_weekly_trends_use_the_ranking_window_and_preserve_byes_and_zeroes(self):
        players = {"a": {"positions": ["WR"], "team": "LV", "name": "A"}}
        history = {5: {"a": -2}, 1: {"a": 100}, 4: {"a": 0}, 3: {}, 2: {"a": 8}}
        ranked = position_rankings(history, players, {}, {"WR": 4, "FLEX": 1}, 1)
        self.assertEqual(ranked["WR"].iloc[0]["Scores"], [8, None, 0, -2])
        self.assertEqual(ranked["WR"].iloc[0]["Last vs prior"], -6)
        self.assertIsNone(ranked["FLEX"].iloc[0]["Last vs prior"])

    def test_league_scores_round_once_per_week_and_equal_averages_survive_cutoff(self):
        weekly = week_points(
            {"a": {"rush_yd": 3}, "b": {"rush_yd": 3, "rec_yd": 3}, "c": {"gp": 1}, "d": {}},
            {"rush_yd": 0.005, "rec_yd": 0.005},
        )
        self.assertEqual(weekly, {"a": 0.02, "b": 0.03, "c": 0})
        players = {pid: {"positions": ["RB"], "team": "LV", "name": pid} for pid in ("a", "b")}
        history = {1: {"a": 0.1, "b": 0.15}, 2: {"a": 0.2, "b": 0.15}}
        table = position_rankings(history, players, {}, {"RB": 2}, 10, {"RB": 1})["RB"]
        self.assertEqual(table["Rank"].tolist(), [1, 1])
        self.assertEqual(table["Pts/G"].tolist(), [0.15, 0.15])

    def test_rankings_use_different_windows_and_the_season_starter_cutoff(self):
        players = {
            "runner": {"positions": ["RB"], "team": "LV", "name": "Starter"},
            "backup": {"positions": ["RB"], "team": "TEN", "name": "Backup"},
            "passer": {"positions": ["QB"], "team": "LV", "name": "Passer"},
        }
        history = {
            1: {"runner": 20, "backup": 0, "passer": 2},
            2: {"runner": 15, "backup": 0, "passer": 3},
            3: {"runner": 5, "backup": 10, "passer": 4},
        }
        rankings = position_rankings(history, players, {}, {"RB": 1, "QB": 3}, 10, {"RB": 1, "QB": 1})
        self.assertEqual(rankings["RB"]["Player"].tolist(), ["Starter"])
        self.assertEqual(rankings["RB"]["Total Pts"].tolist(), [5])
        self.assertEqual(rankings["QB"]["Total Pts"].tolist(), [9])

    def test_starter_filter_uses_prior_scores_not_the_target_weeks_breakout(self):
        players = {**PLAYERS, "backup": {"positions": ["RB"]}}
        history = {1: {"runner": 10, "backup": 1}, 2: {"runner": 8, "backup": 50}}
        limits = starter_limits(["RB", "FLEX", "BN"], 1)
        results = prediction_windows(history, players, ["RB", "FLEX"], limits)
        self.assertEqual(results["Predictions"].tolist(), [1, 2])
        self.assertEqual(results["Mean absolute error"].tolist(), [2, 25.5])

    def test_forecasts_use_only_previous_scores_and_compare_the_same_targets(self):
        history = {
            week: {"passer": week, "runner": score}
            for week, score in enumerate([3, 6, 9, 6, 7, 7], start=1)
        }
        results = prediction_windows(history, PLAYERS, ["QB", "FLEX", "SUPER_FLEX"])
        self.assertEqual(best_lookbacks(results), {"QB": 1, "FLEX": 3, "SUPER_FLEX": 1})
        self.assertEqual(results["Best lookback (weeks)"].tolist(), [1, 3, 1])
        self.assertEqual(results["Mean absolute error"].tolist(), [1, 1.57, 1.5])
        self.assertEqual(results["Predictions"].tolist(), [5, 5, 10])

    def test_bye_is_not_a_zero_and_dual_eligibility_counts_once(self):
        history = {
            1: {"edge": 10},
            2: {"passer": 3},
            3: {"edge": 0},
            4: {"edge": 5},
        }
        results = prediction_windows(history, PLAYERS, ["IDP_FLEX", "QB"])
        self.assertEqual(results["Predictions"].tolist(), [1, 0])
        self.assertEqual(results["Best lookback (weeks)"].dropna().tolist(), [3])
        self.assertEqual(results["Mean absolute error"].dropna().tolist(), [0])

    def test_no_comparisons_in_first_week(self):
        self.assertTrue(prediction_windows({1: {"runner": 7}}, PLAYERS, ["RB"]).empty)


class PointsAllowedTests(unittest.TestCase):
    def test_cancellation_is_neither_a_future_game_nor_a_missing_week(self):
        schedule = [
            {"week": 1, "home": "BUF", "away": "KC", "status": "complete"},
            {"week": 1, "home": "LV", "away": "TEN", "status": "cancelled"},
            {"week": 2, "home": "LV", "away": "TEN", "status": "canceled"},
        ]
        self.assertEqual(completed_weeks(schedule), [1])
        results = points_allowed(schedule, {1: {"runner": ("KC", 10), "passer": ("BUF", 3)}}, PLAYERS, "RB")
        self.assertEqual(results["Team"].tolist(), ["KC", "BUF"])
        self.assertNotIn("Week 1", results)
        self.assertNotIn("Week 2", results)

    def test_highlight_only_the_opposing_week_cell_for_an_eligible_player(self):
        players = {"runner": {"positions": ["RB"], "team": "LV"}, "passer": {"positions": ["QB"], "team": "TEN"}}
        schedule = [
            {"week": 17, "home": "TEN", "away": "LV", "status": "pre_game"},
            {"week": 18, "home": "LV", "away": "TEN", "status": "pre_game"},
        ]
        rankings = points_allowed(schedule, {}, players, "RB")
        styled = highlight_matchups(rankings, {"taxi": ["runner"], "players": ["passer"]}, players, "RB")
        css = styled.to_html().split("</style>")[0]
        self.assertIn("background-color: #ffeb3b", css)
        self.assertIn("row1_col4", css)
        self.assertIn("row1_col5", css)
        self.assertNotIn("row0_", css)

    def test_per_game_rankings_and_remaining_opponents_in_partial_week(self):
        schedule = [
            {"week": 1, "home": "BUF", "away": "KC", "status": "complete"},
            {"week": 2, "home": "KC", "away": "NYJ", "status": "complete"},
            {"week": 2, "home": "BUF", "away": "NE", "status": "in_progress"},
            {"week": 3, "home": "NYJ", "away": "BUF", "status": "pre_game"},
        ]
        history = {
            1: {"passer": ("BUF", 12), "runner": ("BUF", 4), "edge": ("KC", 10)},
            2: {"passer": ("KC", 20), "runner": ("NYJ", -1), "edge": ("NE", 40)},
        }
        self.assertEqual(completed_weeks(schedule), [1])
        ranked = points_allowed(schedule, history, PLAYERS, "SUPER_FLEX").set_index("Team")
        self.assertEqual(ranked.index.tolist(), ["BUF", "KC", "NYJ", "NE"])
        self.assertEqual(ranked["Games"].tolist(), [1, 2, 1, 0])
        self.assertEqual(ranked["Allowed / game"].dropna().tolist(), [16, 10, -1])
        self.assertEqual(ranked.at["BUF", "Scores"], [16, None])
        self.assertEqual(ranked.at["KC", "Scores"], [0, 20])
        self.assertEqual(ranked.at["KC", "Last vs prior"], 20)
        self.assertEqual(ranked["Week 2"].tolist(), ["vs NE", "Played", "Played", "@ BUF"])
        self.assertEqual(ranked["Week 3"].tolist(), ["@ NYJ", "Bye", "vs BUF", "Bye"])
        idp = points_allowed(schedule, history, PLAYERS, "IDP_FLEX")
        self.assertEqual(idp.iloc[0]["Team"], "KC")
        self.assertEqual(idp.iloc[0]["Allowed / game"], 5)

    def test_missing_stats_do_not_count_as_a_shutout(self):
        schedule = [{"week": 1, "home": "BUF", "away": "KC", "status": "complete"}]
        with self.assertRaisesRegex(ValueError, "KC in week 1"):
            points_allowed(schedule, {1: {"runner": ("BUF", 8)}}, PLAYERS, "FLEX")


class DepthChartTests(unittest.TestCase):
    schedule = [
        {"week": 1, "home": "LV", "away": "TEN", "status": "complete"},
        {"week": 2, "home": "TEN", "away": "LV", "status": "pre_game"},
    ]

    def test_returning_starter_changes_superflex_and_free_agent_picks(self):
        directory = {
            "starter": {"position": "QB", "team": "LV", "depth_chart_order": 1},
            "backup": {"fantasy_positions": ["QB"], "team": "LV", "depth_chart_order": 2},
            "other": {"position": "QB", "team": "TEN", "depth_chart_order": 1},
        }
        # Both quarterbacks recorded points when the starter left mid-game.
        history = {1: {"starter": ("TEN", 6), "backup": ("TEN", 30), "other": ("LV", 12)}}
        roster = {"players": ["backup", "other"]}
        other_roster = {"players": ["starter"]}
        for injury, expected in [("Out", "backup"), (None, "other")]:
            with self.subTest(injury=injury):
                directory["starter"]["injury_status"] = injury
                with patch("top_scorers._get_json", return_value=directory):
                    players = fetch_players()
                lineup = suggest_lineup(roster, players, ["SUPER_FLEX"], 2, self.schedule, 2, history, [])
                adds = suggest_free_agents([other_roster], players, ["QB"], self.schedule, 2, history, 2)
                self.assertEqual(lineup[0]["Player"], expected)
                self.assertEqual(adds["QB"][0]["Player"], expected)
                backup = next(row for row in adds["QB"] if row["Player"] == "backup")
                self.assertEqual(backup["Avg pts"], 30)
                if injury:
                    self.assertEqual(backup["Role avg"], 30)
                else:
                    self.assertEqual(backup["Role avg"], 6)
                    self.assertEqual(backup["Projected"], 7.5)

    def test_team_rates_use_all_prior_weeks_and_the_team_at_game_time(self):
        players = {
            pid: {"name": pid, "team": team, "positions": ["QB"], "depth_chart_order": rank}
            for pid, team, rank in [
                ("lv1", "LV", 1), ("lv2", "LV", 2), ("ten1", "TEN", 1),
                ("ten2", "TEN", 2), ("traded", "TEN", None),
            ]
        }
        players["rb"] = {"name": "rb", "team": "LV", "positions": ["RB"]}
        schedule = [
            {"week": w, "home": "LV", "away": "TEN", "status": "complete" if w < 3 else "pre_game"}
            for w in range(1, 4)
        ]
        history = {
            1: {"traded": ("TEN", 30), "rb": ("TEN", 25), "ten1": ("LV", 10), "ten2": ("LV", 5)},
            2: {"lv1": ("TEN", 20), "lv2": ("TEN", 5), "ten1": ("LV", 10), "ten2": ("LV", 5)},
            3: {"lv1": ("TEN", 40), "lv2": ("TEN", 40), "ten1": ("LV", 40)},
        }
        adds = suggest_free_agents(
            [{"players": ["lv1", "ten1", "traded"]}], players, ["QB"], schedule, 3, history, 2
        )
        # Both QBs already scored as backups; do not apply a second discount.
        self.assertEqual({row["Player"]: row["Role avg"] for row in adds["QB"]}, {"lv2": 5, "ten2": 5})
        history[2].update(lv1=("TEN", 5), lv2=("TEN", 20), ten1=("LV", 5), ten2=("LV", 10))
        relief = suggest_free_agents(
            [{"players": ["lv1", "ten1", "traded"]}], players, ["QB"], schedule, 3, history, 2
        )
        # LV's backup scored in relief at a team rate of 5/50. TEN's was 10/20.
        self.assertEqual({row["Player"]: row["Role avg"] for row in relief["QB"]}, {"lv2": 2, "ten2": 5})

    def test_only_missing_teammates_in_the_same_nfl_role_reduce_shared_workloads(self):
        directory = {
            pid: {"position": "WR", "team": "LV", "depth_chart_position": role, "depth_chart_order": rank}
            for pid, role, rank in [
                ("starter", "LWR", 1), ("shared", "LWR", 2), ("fill_in", "LWR", "3"),
                ("slot", "SWR", 2), ("unknown", "LWR", None),
            ]
        }
        with patch("top_scorers._get_json", return_value=directory):
            players = fetch_players()
        # The fill-in played for a different team that week.
        history = {1: {
            "starter": ("TEN", 24), "shared": ("TEN", 12), "fill_in": ("LV", 12),
            "slot": ("LV", 12), "unknown": ("TEN", 3),
        }}
        adds = suggest_free_agents([{"players": []}], players, ["FLEX"], self.schedule, 2, history, 5)
        averages = {row["Player"]: row["Role avg"] for row in adds["FLEX"]}
        self.assertEqual(averages, {"starter": 24, "shared": 12, "fill_in": 1.5, "slot": 12, "unknown": 3})


class FreeAgentTests(unittest.TestCase):
    def test_equal_projections_share_rank_within_each_slot(self):
        players = {pid: {"name": pid, "team": "LV", "positions": ["RB"]} for pid in ("b", "a", "c")}
        history = {1: {"a": ("TEN", 9), "b": ("TEN", 9), "c": ("TEN", 8), "other": ("LV", 3)}}
        rows = suggest_free_agents([{"players": []}], players, ["RB"], DepthChartTests.schedule, 2, history, 3)
        self.assertEqual([(row["Player"], row["Rank"]) for row in rows["RB"]], [("a", 1), ("b", 1), ("c", 3)])

    def test_dual_position_uses_nfl_role_regardless_of_slot_order(self):
        players = {
            "edge": {"name": "Edge", "team": "LV", "positions": ["DL", "LB"], "depth_chart_position": "LB"},
            "other": {"name": "Other", "team": "LV", "positions": ["DL"]},
            "backer": {"name": "Backer", "team": "TEN", "positions": ["LB"]},
        }
        scores = {1: {"edge": ("TEN", 10), "other": ("TEN", 100), "backer": ("LV", 30)}}
        for slots in (["DL", "LB"], ["LB", "DL"]):
            adds = suggest_free_agents(
                [{"players": ["other", "backer"]}], players, slots, DepthChartTests.schedule, 2, scores, 1
            )
            self.assertEqual(adds["DL"][0]["Projected"], 7.5)
            self.assertEqual(adds["LB"], adds["DL"])

    def test_rank_unowned_players_by_adjusted_points_in_each_eligible_slot(self):
        players = {
            "runner": {"name": "Runner", "positions": ["RB"], "team": "LV"},
            "other": {"name": "Other", "positions": ["RB"], "team": "TEN"},
            "passer": {"name": "Passer", "positions": ["QB"], "team": "TEN"},
            "edge": {"name": "Edge", "positions": ["DL", "LB"], "team": "LV"},
        }
        rosters = [{"players": ["owned"], "reserve": ["ir"]}, {"players": None, "taxi": ["rookie"]}]
        scores = {
            "runner": ("TEN", 10), "other": ("LV", 12), "passer": ("LV", 30), "edge": ("TEN", 9)
        }
        for pid in ("owned", "ir", "rookie", "out", "bye", "locked", "retired"):
            players[pid] = {"name": pid, "positions": ["RB"], "team": "LV"}
            scores[pid] = ("TEN", 20)
        players["out"]["injury"] = "Out"
        players["retired"]["status"] = "Retired"
        players["bye"]["team"] = "DET"
        players["locked"]["team"] = "KC"
        schedule = [
            {"week": 1, "home": "LV", "away": "TEN", "status": "complete"},
            {"week": 2, "home": "KC", "away": "BUF", "status": "in_progress"},
            {"week": 2, "home": "LV", "away": "TEN", "status": "pre_game"},
        ]
        slots = ["RB", "RB", "TE", "FLEX", "SUPER_FLEX", "IDP_FLEX", "BN"]
        adds = suggest_free_agents(rosters, players, slots, schedule, 2, {1: scores}, limit=2)
        self.assertEqual(list(adds), ["RB", "TE", "FLEX", "SUPER_FLEX", "IDP_FLEX"])
        self.assertEqual([row["Player"] for row in adds["RB"]], ["Runner", "Other"])
        self.assertEqual(adds["RB"][0]["Opponent"], "TEN")
        self.assertEqual(adds["FLEX"], adds["RB"])
        self.assertEqual([row["Player"] for row in adds["SUPER_FLEX"]], ["Passer", "Runner"])
        self.assertEqual([row["Player"] for row in adds["IDP_FLEX"]], ["Edge"])
        self.assertEqual(adds["TE"], [])

    def test_missing_rosters_cannot_turn_every_player_into_a_free_agent(self):
        with self.assertRaisesRegex(ValueError, "no league rosters"):
            suggest_free_agents([], {}, ["RB"], [], 2, {}, limit=5)


class LineupTests(unittest.TestCase):
    def test_starter_history_combines_duplicate_slots_and_skips_incomplete_league_weeks(self):
        team = {"roster_id": 1, "starters_points": [4, 6, 20]}
        other = {"roster_id": 2, "starters": ["x", "0", "y"], "players_points": {"x": 2, "y": 30}}
        weekly = {1: [team, other], 2: [team], 3: [team, {**other, "players_points": {"y": 12}}]}
        history = lineup_history(weekly, ["RB", "RB", "FLEX", "BN"], [1, 2], 1, "RB")
        self.assertEqual(history.to_dict("records"), [
            {"Week": "W01", "Starters": 10, "League average": 6, "Margin": 4},
        ])

    def test_assignment_handles_repeated_positions_flex_and_dual_eligibility(self):
        players = {**PLAYERS, "end": {"positions": ["DL"]}, "receiver": {"positions": ["WR"]}}
        scores = {"runner": 20, "receiver": 14, "passer": 13, "edge": 11, "end": 9}
        picks = optimal_starters(["SUPER_FLEX", "FLEX", "RB", "DL", "LB", "LB"], players, scores)
        self.assertEqual(picks[:4], ["passer", "receiver", "runner", "end"])
        self.assertCountEqual(picks[4:], ["edge", None])

    def test_matchup_adjustment_locks_and_unavailable_players(self):
        players = {
            pid: {"name": pid, "positions": ["RB"], "team": team}
            for pid, team in {
                "locked": "KC", "late": "LV", "early": "TEN", "bench": "BUF",
                "injured": "LV", "reserve": "LV", "taxi": "LV", "bye": "DET",
            }.items()
        }
        players["injured"]["injury"] = "Out"
        roster = {"players": list(players), "reserve": ["reserve"], "taxi": ["taxi"]}
        schedule = [
            {"week": 1, "home": "LV", "away": "TEN", "status": "complete"},
            {"week": 2, "home": "KC", "away": "BUF", "status": "complete"},
            {"week": 2, "home": "LV", "away": "TEN", "status": "pre_game"},
        ]
        # Prior week's opponents, not the players' current teams, drive the matchup factor.
        matchups = {1: {
            "early": ("LV", 12), "late": ("TEN", 10), "bench": ("TEN", 20),
            "injured": ("TEN", 20), "taxi": ("TEN", 20), "reserve": ("TEN", 20), "bye": ("TEN", 20),
        }}
        rows = suggest_lineup(roster, players, ["RB", "RB", "BN"], 1, schedule, 2, matchups, ["locked", "early"])
        self.assertEqual([row["Player"] for row in rows], ["locked", "late"])
        self.assertEqual(rows[0]["Status"], "Locked")
        self.assertEqual(rows[1]["Opponent"], "TEN")
        self.assertAlmostEqual(rows[1]["Projected"], 14.02)
