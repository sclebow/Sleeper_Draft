import unittest

from season_analysis import completed_weeks, points_allowed, prediction_windows


PLAYERS = {
    "passer": {"positions": ["QB"]},
    "runner": {"positions": ["RB"]},
    "edge": {"positions": ["DL", "LB"]},
}


class PredictionTests(unittest.TestCase):
    def test_forecasts_use_only_previous_scores_and_compare_the_same_targets(self):
        history = {
            week: {"passer": week, "runner": score}
            for week, score in enumerate([3, 6, 9, 6, 7, 7], start=1)
        }
        results = prediction_windows(history, PLAYERS, ["QB", "FLEX", "SUPER_FLEX"])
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
