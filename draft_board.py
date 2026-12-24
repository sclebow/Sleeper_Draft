"""Projected rookie draft order, pick ownership and mock selection."""

import pandas as pd


def standing(roster):
    settings = roster["settings"]
    wins = settings["wins"]
    ties = settings.get("ties") or 0
    games = wins + settings["losses"] + ties
    record = (wins + 0.5 * ties) / games if games else 0
    if settings.get("fpts") is None and games:
        raise ValueError("Cannot break standings ties without Sleeper points for.")
    points = 100 * (settings.get("fpts") or 0) + (settings.get("fpts_decimal") or 0)
    return record, points


def draft_board(settings, rosters, users, trades, year):
    """Project linear rounds; the original roster determines each pick's slot."""
    if not rosters or not settings["draft_rounds"]:
        raise ValueError("No rosters or draft rounds returned for this league.")
    standings = sorted(rosters, key=standing, reverse=True)
    cutoff = settings["playoff_teams"]
    lottery = standings[cutoff:]
    if any(team["settings"].get("ppts") is None for team in lottery):
        raise ValueError("Cannot order non-playoff teams without Sleeper max points.")
    lottery.sort(key=lambda team: 100 * team["settings"]["ppts"] + (team["settings"].get("ppts_decimal") or 0))
    order = lottery + standings[:cutoff][::-1]

    names = {user["user_id"]: user["display_name"] for user in users}
    owners = {
        team["roster_id"]: names.get(team.get("owner_id"), f"Roster {team['roster_id']}")
        for team in rosters
    }
    transfers = {
        (trade["round"], trade["roster_id"]): trade["owner_id"]
        for trade in trades if str(trade["season"]) == str(year)
    }
    rows = []
    for number in range(1, settings["draft_rounds"] + 1):
        for index, team in enumerate(order, 1):
            original = team["roster_id"]
            owner = transfers.get((number, original), original)
            if owner not in owners:
                raise ValueError(f"Unknown roster for pick {number}.{index:02d}.")
            rows.append({
                "overall_pick": len(rows) + 1,
                "shortened": f"{number}.{index:02d}",
                "current_owner": owners[owner],
            })
    return pd.DataFrame(rows)


def latest_mock(mocks, picks):
    """Only project dated non-premium Superflex mocks with actual selections."""
    if picks.empty or mocks.empty:
        return None
    dates = pd.to_datetime(mocks["published"], errors="coerce", utc=True, format="mixed")
    eligible = (
        mocks["format"].eq("Superflex")
        & mocks["premium"].isna()
        & ~mocks["title"].str.contains(r"\b(?:1QB|TEP|(?:TE|tight end) premium)\b", case=False, na=False)
        & mocks["mock_id"].isin(picks["mock_id"])
        & dates.notna()
    )
    if not eligible.any():
        return None
    return mocks.loc[dates[eligible].idxmax()]


def project_picks(board, picks):
    """Map source slots to overall picks before joining to a possibly different league size."""
    width = picks["pick_in_round"].max()
    selections = picks.assign(overall_pick=(picks["round"] - 1) * width + picks["pick_in_round"])
    return board.merge(
        selections[["overall_pick", "player", "position", "school"]],
        on="overall_pick", how="left", validate="one_to_one",
    )
