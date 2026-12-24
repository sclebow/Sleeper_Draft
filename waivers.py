"""Waiver and free-agent returns during each manager's actual holding period."""

from collections import defaultdict
from statistics import mean

import pandas as pd

from returns import cutoff_week, first_unsettled_week, season_fraction, trade_date
from season_analysis import completed_weeks
from season_data import roster_labels
from top_scorers import roster_player_ids


SOURCES = {"waiver": "Waiver", "free_agent": "Free agent"}


def winning_bid(move):
    bid = (move.get("settings") or {}).get("waiver_bid")
    if bid is None:
        return 0 if move["type"] == "free_agent" else None
    if isinstance(bid, str) and bid.isdecimal():
        bid = int(bid)
    if type(bid) is not int or bid < 0:
        raise ValueError(f"Invalid FAAB bid for transaction {move['transaction_id']}.")
    return bid


def pickup_history(seasons, transactions, schedules, outlook):
    """Replay completed moves oldest first. A trade ends credit but never starts it."""
    data = outlook.data
    names, held, rows = {}, {}, []
    previous = None
    for league, rosters, users in sorted(seasons, key=lambda item: int(item[0]["season"])):
        year = int(league["season"])
        labels = roster_labels(rosters, users)
        managers = {}
        for roster in rosters:
            rid = roster["roster_id"]
            manager = roster.get("owner_id") or f"{league['league_id']}:{rid}"
            managers[rid] = manager
            names[manager] = labels[rid]

        if year not in transactions or previous != year - 1:
            held.clear()
        previous = year
        if year not in transactions:
            continue
        schedule = schedules.get(year, [])
        current = year == data.season
        scores = data.current if current else data.history.get(year, [])
        numbers = data.current_weeks if current else completed_weeks(schedule)
        if numbers and len(numbers) != len(scores):
            raise ValueError(f"Scoring weeks do not match the {year} schedule.")
        weekly = {n: week for n, week in zip(numbers or range(1, len(scores) + 1), scores)
                  if not current or n not in data.partial_weeks}
        weight = season_fraction(data) if current else 1
        owners = {pid: managers[r["roster_id"]] for r in rosters for pid in roster_player_ids(r)}

        def credit(pid, row, until=None):
            start = row["After week"] if row["Season"] == year else 0
            available = [n for n in weekly if n > start]
            if not available:
                return
            points = round(sum(weekly[n].get(pid, 0) for n in available if until is None or n < until), 2)
            row["Points"] = (row["Points"] or 0) + points
            value = outlook.production(pid, year, points)
            if value is not None:
                value *= weight
                row["Realized"] = (row["Realized"] or 0) + value
                if row["Season"] == year:
                    row["First season"] = value
                    row["Weeks available"] = len(available)

        # completed_transactions is newest first, including trades and drop-only moves.
        for move in reversed(transactions[year]):
            adds, drops = move.get("adds") or {}, move.get("drops") or {}
            for pid in adds.keys() | drops.keys():
                if pid in held:
                    row = held.pop(pid)
                    if managers.get(drops.get(pid)) == row["Manager"]:
                        credit(pid, row, first_unsettled_week(move, schedule))
                        row["Status"] = "Traded" if move["type"] == "trade" else "Dropped"
                    else:
                        row["Status"] = "Unverified exit"
            if move["type"] not in SOURCES or not adds:
                continue
            bid = winning_bid(move)
            if bid and len(set(adds.values())) > 1:
                raise ValueError(f"Cannot attribute a shared bid across rosters in {year}.")
            shared = bool(bid) and len(adds) > 1
            for index, (pid, rid) in enumerate(adds.items()):
                if rid not in managers:
                    raise ValueError(f"Unknown roster {rid} on a {year} pickup.")
                row = {
                    "Season": year, "Manager": managers[rid], "Source": SOURCES[move["type"]],
                    "Added": trade_date(move) or f"Week {move['leg']}",
                    "After week": cutoff_week(move, schedule),
                    "Player": outlook.names.get(pid, pid), "Pos": "/".join(outlook.positions.get(pid, ())),
                    "FAAB": None if shared and index else bid,
                    "Bid": "Shared" if shared else "Unknown" if bid is None else "Known",
                    "Budget": (league.get("settings") or {}).get("waiver_budget"),
                    "Weeks available": None, "Points": None, "First season": None, "Realized": None,
                    "Potential": None, "Status": "Last verified in " + str(year),
                }
                rows.append(row)
                held[pid] = row

        for pid, row in list(held.items()):
            if owners.get(pid) != row["Manager"]:
                row["Status"] = "Unverified exit"
                del held[pid]
                continue
            credit(pid, row)
            row["Status"] = f"Last verified in {year}"
            if current:
                row["Status"] = "Retained"
                forecasts = outlook.project(pid)
                if forecasts:
                    row["Potential"] = sum(p.value for p in forecasts.values())
    return names, rows


def paid_return(rows):
    paid = [row for row in rows if row["Bid"] == "Known" and row["FAAB"] and row["First season"] is not None]
    if not paid:
        return None
    return sum(r["First season"] for r in paid) / sum(r["FAAB"] for r in paid)


def performance(rows):
    valued = [row["First season"] for row in rows if row["First season"] is not None]
    edges = [row["Edge"] for row in rows if row["Edge"] is not None]
    gross = [row["Gross edge"] for row in rows if row["Gross edge"] is not None]
    totals = {}
    for field in ("Points", "Realized", "Potential", "FAAB"):
        values = [r[field] for r in rows if r[field] is not None]
        totals[field] = sum(values) if values else None
    return {
        "Adds": len(rows), "Compared": len(edges),
        "Edge per add": mean(edges) if edges else None,
        "Gross edge/add": mean(gross) if gross else None,
        "FAAB": totals.pop("FAAB"), "Paid value/$": paid_return(rows),
        "Above peers": sum(edge > 0 for edge in edges) / len(edges) if edges else None, "Rated": len(valued),
        "First season/add": mean(valued) if valued else None,
        **totals,
        "Retained": sum(row["Status"] == "Retained" for row in rows),
    }


def peer_edges(mine, peers, field, output):
    rated = [r for r in peers if r[field] is not None]
    weeks = sum(r["Weeks available"] for r in rated)
    pace = sum(r[field] for r in rated) / weeks if weeks else None
    for row in mine:
        row[output] = None
        if pace is not None and row[field] is not None:
            row[output] = round(row[field] - pace * row["Weeks available"], 10)


def waiver_tables(names, pickups, completed, source=None, adjust=True):
    """Compare each pickup with other teams' acquisition-season value per available week."""
    rows = [{**row, "Team": names[row["Manager"]]} for row in pickups if not source or row["Source"] == source]
    by_team, by_year = defaultdict(list), defaultdict(list)
    for row in rows:
        by_team[row["Manager"]].append(row)
        by_year[row["Season"]].append(row)

    prices = {year: paid_return(group) for year, group in by_year.items()}
    for row in rows:
        row["Net value"] = None
        if row["Bid"] == "Known" and row["First season"] is not None:
            cost = row["FAAB"] * prices[row["Season"]] if row["FAAB"] else 0
            row["Net value"] = row["First season"] - cost

    annual = []
    changes = {}
    for manager, name in names.items():
        history = []
        for year, group in sorted(by_year.items()):
            mine = [r for r in group if r["Manager"] == manager]
            if not mine:
                continue
            peers = [r for r in group if r["Manager"] != manager]
            peer_edges(mine, peers, "First season", "Gross edge")
            if adjust:
                peer_edges(mine, peers, "Net value", "Edge")
            else:
                for row in mine:
                    row["Edge"] = row["Gross edge"]
            stats = performance(mine)
            budget = mine[0]["Budget"]
            stats["Budget used"] = stats["FAAB"] / budget if budget and stats["FAAB"] is not None else None
            stats["League value/$"] = prices[year]
            annual.append({"Manager": manager, "Team": name, "Season": year, **stats})
            if year in completed and stats["Compared"]:
                history.append((year, stats["Edge per add"]))
        if len(history) >= 2:
            changes[manager] = {"From": str(history[0][0]), "To": str(history[-1][0]),
                                "Edge change": history[-1][1] - history[0][1]}
    board = pd.DataFrame([
        {"Manager": manager, "Team": name, **performance(by_team[manager]),
         "Edge change": None, **changes.get(manager, {})}
        for manager, name in names.items()
    ]).round(2).sort_values("Edge per add", ascending=False, kind="stable")
    board.insert(0, "Rank", board["Edge per add"].rank(ascending=False, method="min").astype("Int64"))
    details = pd.DataFrame(rows)
    if not details.empty:
        details = details.drop(columns="Budget")
    return board, pd.DataFrame(annual).round(2), details.round(2)
