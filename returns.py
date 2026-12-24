"""Measure what the assets in a draft or trade produced and what remains ahead."""

from collections import defaultdict
from datetime import datetime, timezone

import pandas as pd

from picks import Pick


RETURN_NOTE = (
    "Points are regular-season points since acquisition under today's league scoring, including "
    "bench production. Realized value sums each season's points relative to that position's "
    "average starter, scaled by 100 and today's waiver scarcity. The current season is weighted "
    "by the fraction played. Potential adds projected value over the next five seasons, not "
    "today's dynasty rating. Total adds the two. These are asset returns as if held, not points "
    "actually started or proceeds from subsequent moves. Partial returns count only available data."
)


def result(asset, points, realized, forecasts, notes, off_roster=False):
    if realized is not None:
        realized = round(realized, 2)
    potential = round(sum(forecasts.values()), 2) if forecasts or off_roster else None
    total = None if realized is None and potential is None else (realized or 0) + (potential or 0)
    return {
        "Asset": asset, "Points": points, "Realized": realized, "Potential": potential,
        "Total": total, "Years projected": len(forecasts), "Notes": "; ".join(notes),
    }


def season_fraction(data):
    """Use scheduled games, falling back to week counts for histories without game counts."""
    fraction = getattr(data, "played_fraction", None)
    if fraction is not None:
        return fraction
    return len(data.current) / (len(data.current) + (data.remaining or 0)) if data.current else 0


def player_return(outlook, pid, year, after_week=0, name=None):
    """Keep retired players' scored weeks, never credit weeks before acquisition."""
    data = outlook.data
    points = realized = 0
    notes = []
    for season in range(year, data.season + 1):
        weeks = data.current if season == data.season else data.history.get(season)
        if not weeks:
            if season < data.season or data.remaining is None:
                notes.append(f"Missing {season}")
            continue
        numbers = data.current_weeks if season == data.season else ()
        scores = zip(numbers or range(1, len(weeks) + 1), weeks)
        scored = round(sum(w.get(pid, 0) for n, w in scores if season > year or n > after_week), 2)
        points += scored
        value = outlook.production(pid, season, scored)
        if value is None:
            if scored:
                notes.append(f"No {season} benchmark")
            continue
        if season == data.season and data.remaining:
            value *= season_fraction(data)
        realized += value
    forecasts = {y: p.value for y, p in outlook.project(pid).items()}
    if pid not in outlook.positions:
        notes.append("Missing player or ineligible position")
        realized = None
    elif pid not in outlook.pool:
        notes.append("Not on an NFL roster")
    elif len(forecasts) < len(outlook.targets):
        notes.append("Limited projection history")
    return result(name or outlook.names.get(pid, pid), points, realized, forecasts, notes,
                  off_roster=pid in outlook.positions and pid not in outlook.pool)


def draft_report(draft, outlook):
    rows = []
    for row in draft.selections:
        pid = row["player_id"]
        meta = row.get("metadata") or {}
        name = " ".join(filter(None, (meta.get("first_name"), meta.get("last_name"))))
        roster = row["roster_id"]
        rows.append({
            "Overall": row["pick_no"], "Round": row["round"], "Roster": roster,
            "Team": draft.labels.get(roster, f"Roster {roster}"),
            "Position": meta.get("position") or "/".join(outlook.positions.get(pid, ())),
            "Draft age": outlook.age_at(pid, draft.year),
            **player_return(outlook, pid, draft.year, name=name),
        })
    picks = pd.DataFrame(rows).sort_values("Overall")
    for column in ("Realized", "Potential", "Total"):
        picks[column] = pd.to_numeric(picks[column])
    picks["vs round avg"] = picks["Total"] - picks.groupby("Round")["Total"].transform("mean")
    grouped = picks.groupby(["Roster", "Team"], dropna=False)
    teams = grouped[["Points", "Realized", "Potential", "Total", "vs round avg"]].sum(min_count=1)
    teams.insert(0, "Picks", grouped.size())
    teams.insert(1, "Valued", grouped["Total"].count())
    teams["Per pick"] = grouped["Total"].mean()
    teams = teams.reset_index()
    return teams.sort_values("Total", ascending=False).round(2), picks.round(2)


def trade_date(trade):
    timestamp = trade.get("status_updated") or trade.get("created")
    if timestamp:
        return datetime.fromtimestamp(timestamp / 1000, timezone.utc).date().isoformat()
    return None


def cutoff_week(trade, schedule):
    """Count only full weeks after the deal; offseason trades can be filed under leg 1."""
    date = trade_date(trade)
    starts = [game for game in schedule if game.get("date")]
    if date and starts and len(starts) == len(schedule):
        return max((game["week"] for game in starts if str(game["date"])[:10] <= date), default=0)
    return int(trade.get("leg") or 0)


def first_unsettled_week(trade, schedule):
    """Before a deal, use weeks whose last scheduled game predates the trade."""
    date = trade_date(trade)
    if date and schedule and all(game.get("date") for game in schedule):
        return min((game["week"] for game in schedule if str(game["date"])[:10] >= date),
                   default=max(game["week"] for game in schedule) + 1)
    return int(trade.get("leg") or 0)


def pick_results(drafts):
    selected = defaultdict(list)
    for draft in drafts:
        for row in draft.selections:
            pick = draft.pick(row)
            if pick:
                selected[pick].append(row["player_id"])
    return selected


def pick_return(pick, labels, selected, capital, outlook, year, cutoff):
    label = pick.label(labels)
    players = selected.get(pick, [])
    if len(players) == 1:
        pid = players[0]
        return player_return(outlook, pid, max(year, pick.year), cutoff if year >= pick.year else 0,
                             name=f"{label} -> {outlook.names.get(pid, pid)}")
    if players or not capital or pick.key not in capital.picks:
        return result(label, None, None, {}, ["Cannot resolve draft slot"])
    forecast = capital.forecasts[pick.key]
    return result(label, 0, 0 if forecast else None, forecast, ["Unspent pick" if forecast else "No round history"])


def trade_report(trade, year, labels, outlook, selected, capital, schedule):
    cutoff = cutoff_week(trade, schedule)
    moves = []
    adds, drops = trade.get("adds") or {}, trade.get("drops") or {}
    for pid in sorted(adds.keys() | drops.keys()):
        moves.append((drops.get(pid), adds.get(pid), player_return(outlook, pid, year, cutoff)))
    for row in trade.get("draft_picks") or []:
        pick = Pick(int(row["season"]), int(row["round"]), int(row["roster_id"]))
        moves.append((row.get("previous_owner_id"), row["owner_id"],
                      pick_return(pick, labels, selected, capital, outlook, year, cutoff)))
    for budget in trade.get("waiver_budget") or []:
        moves.append((budget["sender"], budget["receiver"],
                      result(f"{budget['amount']} FAAB", None, None, {}, ["No production estimate"])))
    if not moves:
        raise ValueError(f"No asset details for trade {trade['transaction_id']}.")

    participants = set(trade.get("roster_ids") or [])
    for sender, receiver, _ in moves:
        participants.update(r for r in (sender, receiver) if r is not None)
    details, summaries = [], []
    for sender, receiver, asset in moves:
        if len(participants) == 2:
            if sender is None and receiver in participants:
                sender, = participants - {receiver}
            if receiver is None and sender in participants:
                receiver, = participants - {sender}
        details.append({
            "From": labels.get(sender, f"Roster {sender}"), "To": labels.get(receiver, f"Roster {receiver}"),
            "Sender": sender, "Receiver": receiver, **asset,
        })
    unpriced = any(row["Total"] is None or None in (row["Sender"], row["Receiver"]) for row in details)
    for rid in sorted(participants):
        incoming = [item for item in details if item["Receiver"] == rid]
        outgoing = [item for item in details if item["Sender"] == rid]

        def net(column):
            return sum(row[column] or 0 for row in incoming) - sum(row[column] or 0 for row in outgoing)

        summaries.append({
            "Roster": rid, "Team": labels.get(rid, f"Roster {rid}"),
            "Received": ", ".join(item["Asset"] for item in incoming),
            "Sent": ", ".join(item["Asset"] for item in outgoing),
            "Net realized": net("Realized"), "Net potential": net("Potential"),
            "Net total": None if unpriced else net("Total"),
        })
    return summaries, details


def trade_trend(rows, roster):
    """Walk one team's priced deals from oldest to newest; never net opposing sides together."""
    deals = [row for row in reversed(rows) if row["Roster"] == roster and row["Net total"] is not None]
    if not deals:
        return pd.DataFrame()
    frame = pd.DataFrame(deals)
    columns = ["Net realized", "Net potential", "Net total"]
    trend = frame[columns].cumsum().round(2)
    trend.insert(0, "Deal", [f"{i:02} · {row['Date']}" for i, row in enumerate(deals, 1)])
    return trend
