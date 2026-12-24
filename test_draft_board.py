import unittest

import pandas as pd

from draft_board import compatible_mocks, draft_board, latest_mock, mock_movement, project_picks


class DraftBoardTests(unittest.TestCase):
    def test_tied_record_max_points_and_traded_original_slots(self):
        settings = {"playoff_teams": 2, "draft_rounds": 2}
        rosters = [
            {"roster_id": rid, "owner_id": str(rid), "settings": {
                "wins": 6, "losses": 7 - ties, "ties": ties, "fpts": points,
                "fpts_decimal": rid, "ppts": 800, "ppts_decimal": max_decimal,
            }}
            for rid, ties, points, max_decimal in [
                (1, 0, 500, 70), (2, 0, 400, 9), (3, 1, 350, 5), (4, 1, 350, 4),
            ]
        ]
        users = [{"user_id": str(i), "display_name": f"Team {i}"} for i in (1, 2, 3)]
        trades = [
            {"season": "2028", "round": 1, "roster_id": 2, "owner_id": 3},
            {"season": "2027", "round": 2, "roster_id": 2, "owner_id": 1},
        ]
        board = draft_board(settings, rosters, users, trades, 2028)
        self.assertEqual(board["current_owner"].tolist(), [
            "Team 3", "Team 1", "Team 3", "Roster 4",
            "Team 2", "Team 1", "Team 3", "Roster 4",
        ])

    def test_latest_compatible_mock_with_picks_and_different_league_size(self):
        mocks = pd.DataFrame([
            {"mock_id": key, "format": "Superflex", "title": "Rookie mock", "premium": premium, "published": date}
            for key, premium, date in [
                ("target", None, "2026-10-10T22:00:00-05:00"), ("older", None, "2026-10-11T01:00:00Z"),
                ("premium", "TEP", "2026-11-01"), ("empty", None, "2026-12-01"), ("unknown", None, None),
            ]
        ])
        picks = pd.DataFrame([
            {"mock_id": key, "round": number, "pick_in_round": index,
             "player": player, "position": "WR", "school": "School"}
            for key in ("target", "older", "premium", "unknown")
            for number, index, player in [(1, 1, "A"), (1, 3, "B"), (2, 1, "C")]
        ])
        self.assertEqual(latest_mock(mocks, picks)["mock_id"], "target")
        self.assertIsNone(latest_mock(mocks, picks[picks["mock_id"] == "premium"]))
        board = pd.DataFrame({"overall_pick": [1, 2, 3, 4], "shortened": ["1.01", "1.02", "2.01", "2.02"]})
        result = project_picks(board, picks[picks["mock_id"] == "target"])
        self.assertEqual(result.set_index("shortened")["player"].fillna("").to_dict(), {
            "1.01": "A", "1.02": "", "2.01": "B", "2.02": "C",
        })
        picks.loc[(picks["mock_id"] == "older") & (picks["player"] == "B"), "pick_in_round"] = 5
        movement = mock_movement(compatible_mocks(mocks, picks), picks).set_index("player")
        self.assertEqual(movement.loc["C", ["Latest", "Previous", "Moved up"]].tolist(), [4, 6, 2])
