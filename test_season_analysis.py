import unittest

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


PLAYERS = {
    "passer": {"positions": ["QB"]},
    "runner": {"positions": ["RB"]},
    "edge": {"positions": ["DL", "LB"]},
}


class PredictionTests(unittest.TestCase):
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
    def test_highlight_only_the_opposing_week_cell_for_an_eligible_player(self):
        players = {"runner": {"positions": ["RB"], "team": "LV"}, "passer": {"positions": ["QB"], "team": "TEN"}}
        schedule = [
            {"week": 17, "home": "TEN", "away": "LV", "status": "pre_game"},
            {"week": 18, "home": "LV", "away": "TEN", "status": "pre_game"},
        ]
        rankings = points_allowed(schedule, {}, players, "RB")
        styled = highlight_matchups(rankings, {"players": ["runner", "passer"]}, players, "RB")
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
        self.assertEqual(ranked["Week 2"].tolist(), ["vs NE", "Played", "Played", "@ BUF"])
        self.assertEqual(ranked["Week 3"].tolist(), ["@ NYJ", "Bye", "vs BUF", "Bye"])
        idp = points_allowed(schedule, history, PLAYERS, "IDP_FLEX")
        self.assertEqual(idp.iloc[0]["Team"], "KC")
        self.assertEqual(idp.iloc[0]["Allowed / game"], 5)

    def test_missing_stats_do_not_count_as_a_shutout(self):
        schedule = [{"week": 1, "home": "BUF", "away": "KC", "status": "complete"}]
        with self.assertRaisesRegex(ValueError, "KC in week 1"):
            points_allowed(schedule, {1: {"runner": ("BUF", 8)}}, PLAYERS, "FLEX")


class FreeAgentTests(unittest.TestCase):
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
        for pid in ("owned", "ir", "rookie", "out", "bye", "locked"):
            players[pid] = {"name": pid, "positions": ["RB"], "team": "LV"}
            scores[pid] = ("TEN", 20)
        players["out"]["injury"] = "Out"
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
