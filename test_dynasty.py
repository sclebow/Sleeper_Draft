import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from dynasty import draft_profiles, dynasty_rankings


class DynastyTests(unittest.TestCase):
    def test_profiles_use_overall_pick_and_skip_ambiguous_ids(self):
        profiles = draft_profiles(
            b"sleeper_id,draft_pick,draft_ovr,age\n"
            b"9493,42,177,25.6\n5947,NA,NA,30\nNA,1,1,24\n133,1,55,32\n133,2,185,40\n"
        )
        self.assertEqual(profiles, {"9493": (177, 25), "5947": (None, 30)})

    def test_age_draft_capital_and_recent_performance_change_value(self):
        players = {
            pid: {"name": pid, "positions": ["WR"], "team": "TEN", "age": 32 if pid == "older" else 23}
            for pid in ("young", "older", "declining", "early", "late")
        }
        current = [{"young": 20, "older": 20, "declining": 0}]
        previous = [{"young": 0, "older": 0, "declining": 20}]
        profiles = {"early": (5, 23), "late": (105, 23)}
        rankings = dynasty_rankings(
            players, [{"roster_id": 1}], ["FLEX", "SUPER_FLEX"], profiles, current, previous
        ).set_index("Player")
        self.assertEqual(len(rankings), 5)
        self.assertEqual(rankings.loc["young", "Weighted Pts/G"], 13.33)
        self.assertEqual(rankings.loc["young", "GP"], 2)
        values = rankings["Dynasty value"]
        self.assertGreater(values["young"], values["older"])
        self.assertGreater(values["young"], values["declining"])
        self.assertGreater(values["early"], values["late"])
        self.assertGreater(values["late"], 0)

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
        schedule = [{"week": 1, "status": "complete"}, {"week": 2, "status": "in_progress"}]
        with (
            patch("season_data.get_league", return_value=(league, rosters, users)),
            patch("season_data.get_players", return_value=players),
            patch("season_data.get_schedule", return_value=schedule),
            patch("season_data.get_week_points", return_value={"starter": 15, "free": 10}) as scores,
            patch("requests.get") as get,
        ):
            get.return_value.content = b"sleeper_id,draft_ovr,age\nrookie,40,21\n"
            app = AppTest.from_file("pages/5_Dynasty_Values.py").run()
            self.assertFalse(app.exception)
            self.assertEqual([call.args[:2] for call in scores.call_args_list], [("2026", 1), ("2025", 1)])
            table = app.dataframe[0].value.set_index("Player")
            self.assertEqual(len(table), 4)
            self.assertEqual(table.loc["rookie", "Fantasy Team"], "Wolves (Coach)")
            self.assertEqual(table.loc["injured", "Fantasy Team"], "Roster 2")
            app.selectbox[1].select("LV").run()
            self.assertCountEqual(app.dataframe[0].value["Player"], ["free", "rookie"])
            app.selectbox[2].select("Free agents").run()
            self.assertEqual(app.dataframe[0].value["Player"].tolist(), ["free"])
            self.assertEqual(app.dataframe[0].value.iloc[0]["Rank"], table.loc["free", "Rank"])
            app.selectbox[0].select(1).run()
            self.assertTrue(app.info)
            app.selectbox[2].select("Rostered").run()
            self.assertEqual(app.dataframe[0].value["Player"].tolist(), ["rookie"])
