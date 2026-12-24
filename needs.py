"""League-relative starting lineup gaps, measured separately for each period."""

from collections import Counter
from statistics import mean

import pandas as pd

from dynasty import league_positions, starter_counts
from outlook import best_lineup, forecast_years, player_forecasts, portfolios, season_shares, season_values
from returns import first_unsettled_week, season_fraction
from top_scorers import eligible_positions, lineup_slots, slot_label


NEEDS_NOTE = (
    "Gap is the amount a team's starters fall short of the league average for the same slots "
    "in the same period. Extra strength elsewhere doesn't cancel a gap. Each player starts once; "
    "repeated slots are added together. Now uses dynasty values. Future seasons re-optimize "
    "lineups with projected players and available draft picks. Missing forecasts contribute no "
    "coverage; a slot with no positive league benchmark is left unrated."
)


def slot_values(slots, positions, values, assets):
    """Assign the optimal lineup, preferring the stronger starter in interchangeable dedicated slots."""
    ordered = sorted(lineup_slots(slots), key=lambda slot: len(eligible_positions(slot)))
    starters = best_lineup(ordered, positions, values, assets)
    totals = Counter()
    for i, slot in enumerate(ordered):
        eligible = set(eligible_positions(slot))
        for j in range(i + 1, len(ordered)):
            current, alternative = starters[i], starters[j]
            if not alternative or (current and values[current] >= values[alternative]):
                continue
            if eligible.isdisjoint(positions[alternative]):
                continue
            if not current or not set(eligible_positions(ordered[j])).isdisjoint(positions[current]):
                starters[i], starters[j] = alternative, current
        totals[slot] += values[starters[i]] if starters[i] else 0
    return totals


def benchmarks(lineups):
    return {slot: mean(team[slot] for team in lineups.values()) for slot in next(iter(lineups.values()))}


def gaps(before, after, target):
    for slot, average in target.items():
        if average > 0:
            yield slot, max(average - before[slot], 0), max(average - after[slot], 0)


class Needs:
    def __init__(self, rosters, slots, rankings, outlook, capital=None, start=None):
        self.slots = slots
        self.positions = outlook.positions
        self.capital = capital
        self.owned = portfolios(rosters, capital)
        self.projections = player_forecasts(self.owned, outlook, capital)
        self.values, self.weights = {}, {}
        if start is None:
            self.values[None] = rankings["Dynasty value"].astype(float).to_dict()
            data = outlook.data
            # Before opening day the first projected year already includes the full season.
            self.weights[None] = 1 - season_fraction(data) if data.current and data.remaining else 0
        for year in forecast_years(self.owned, self.projections, capital):
            if start is None or year >= start:
                self.values[year] = season_values(self.projections, year)
                self.weights[year] = 1
        self.before, self.targets, self._lineups = {}, {}, {}
        for year in self.values:
            self.before[year] = {rid: self.lineup(assets, year) for rid, assets in self.owned.items()}
            self.targets[year] = benchmarks(self.before[year])

    def lineup(self, assets, year):
        if not year or not self.capital:
            return slot_values(self.slots, self.positions, self.values[year], assets)
        # Suggestions often differ only by a pick that hasn't arrived yet.
        key = year, frozenset(pid for pid in assets if pid in self.values[year]
                              or year in self.capital.forecasts.get(pid, {}))
        if key in self._lineups:
            return self._lineups[key]
        expected = Counter()
        for weight, players, scores in self.capital.scenarios(self.positions, self.values[year], assets, year):
            for slot, value in slot_values(self.slots, players, scores, players).items():
                expected[slot] += weight * value
        self._lineups[key] = expected
        return expected

    def report(self, team):
        rows = []
        for slot, count in Counter(lineup_slots(self.slots)).items():
            row = {"Position": slot_label(slot), "Starts": count}
            covered, rated, shortfalls = [], [], []
            for year, target in self.targets.items():
                value, average = self.before[year][team][slot], target[slot]
                margin = round(value - average, 2) if average > 0 else None
                if year is None:
                    row.update({"Now": round(value, 2), "League avg": round(average, 2),
                                "Gap now": max(0, -margin) if margin is not None else None})
                else:
                    row[str(year)] = margin
                    if margin is not None:
                        rated.append(year)
                        (covered if margin >= 0 else shortfalls).append(year)
            row["Years at/above avg"] = len(covered)
            row["Years rated"] = len(rated)
            row["First projected gap"] = str(shortfalls[0]) if shortfalls else None
            rows.append(row)
        table = pd.DataFrame(rows)
        if "Gap now" in table:
            table = table.sort_values("Gap now", ascending=False, kind="stable")
        return table

    def changes(self, team, sends, receives):
        assets = (self.owned[team] - set(sends)) | set(receives)
        rows = []
        for year in self.targets:
            rows.extend(self.period_changes(team, self.lineup(assets, year), year))
        return rows

    def period_changes(self, team, after, year):
        for slot, old, new in gaps(self.before[year][team], after, self.targets[year]):
            if old or new:
                yield {
                    "Season": str(year or "Now"), "Position": slot_label(slot),
                    "Gap before": old, "Gap after": new,
                    "Weighted relief": round((old - new) * self.weights[year], 2),
                }


def trade_snapshot(rosters, transactions, trade, drafts, year):
    """Undo subsequent transactions, then the trade, on the selected season's rosters."""
    when = trade.get("status_updated") or trade.get("created")
    if not when:
        raise ValueError("Missing transaction timestamp.")
    owned = portfolios(rosters, None)
    if not trade.get("roster_ids") or not set(trade["roster_ids"]) <= owned.keys():
        raise ValueError("Missing participating rosters.")
    events = []
    for row in transactions:
        time = row.get("status_updated") or row.get("created")
        if not (row.get("adds") or row.get("drops")):
            continue
        if not time:
            raise ValueError("Missing transaction timestamp.")
        if time >= when and row["transaction_id"] != trade["transaction_id"]:
            if time == when:
                raise ValueError("Cannot establish the order of simultaneous transactions.")
            events.append((time, row.get("adds") or {}, row.get("drops") or {}))
    for draft in drafts:
        if draft.year != year or not draft.selections:
            continue
        if not draft.started:
            raise ValueError("Missing draft timestamp.")
        if draft.started <= when and draft.last_pick and draft.last_pick >= when:
            raise ValueError("A draft was in progress and pick timestamps are unavailable.")
        if draft.started > when:
            events.append((draft.started, {p["player_id"]: p["roster_id"] for p in draft.selections}, {}))

    def undo(adds, drops):
        for pid, rid in adds.items():
            if pid not in owned.get(rid, set()):
                raise ValueError("The league transaction log does not match the recorded rosters.")
            owned[rid].remove(pid)
        for pid, rid in drops.items():
            if rid not in owned or any(pid in players for players in owned.values()):
                raise ValueError("Cannot reconstruct a unique roster for a moved player.")
            owned[rid].add(pid)

    for _, adds, drops in sorted(events, key=lambda event: event[0], reverse=True):
        undo(adds, drops)
    after = {rid: players.copy() for rid, players in owned.items()}
    undo(trade.get("adds") or {}, trade.get("drops") or {})
    return owned, after


def historical_needs(league, rosters, transactions, trade, drafts, schedule, outlook, players=None):
    """Immediate player fit only; never use later production or today's NFL roster status."""
    year, slots = int(league["season"]), league["roster_positions"]
    before, after = trade_snapshot(rosters, transactions, trade, drafts, year)
    cutoff = first_unsettled_week(trade, schedule)
    data = outlook.data
    weeks = data.current if year == data.season else data.history.get(year, [])
    numbers = data.current_weeks if year == data.season else ()
    prior = [w for n, w in zip(numbers or range(1, len(weeks) + 1), weeks) if n < cutoff]
    source = f"{year} before week {cutoff}"
    if not prior:
        prior = data.history.get(year - 1)
        source = str(year - 1)
    if not prior:
        raise ValueError("No scoring history before this trade.")
    positions = league_positions(players, slots) if players is not None else outlook.positions
    eligible = {pos for slot in lineup_slots(slots) for pos in eligible_positions(slot)}
    counts = starter_counts(slots, len(rosters), eligible)
    _, shares, _, _ = season_shares(prior, positions, counts)
    values = Counter()
    for scores in shares.values():
        for pid, share in scores.items():
            values[pid] = max(values[pid], 100 * share)
    lineups = {rid: slot_values(slots, positions, values, roster) for rid, roster in before.items()}
    target = benchmarks(lineups)
    rows = []
    for rid in trade["roster_ids"]:
        updated = slot_values(slots, positions, values, after[rid])
        for slot, old, new in gaps(lineups[rid], updated, target):
            rows.append({"Roster": rid, "Position": slot_label(slot), "Gap before": old,
                         "Gap after": new, "Relief": old - new})
    return pd.DataFrame(rows).round(2), source
