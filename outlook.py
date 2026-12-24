"""Multi-season player and roster outlooks fitted directly on each horizon of league-scored history."""

from collections import defaultdict
from typing import NamedTuple

import numpy as np
import pandas as pd

from dynasty import (
    MIN_AGE_SAMPLES,
    MIN_SEASON_GAMES,
    draft_capital,
    league_positions,
    season_games,
    starter_counts,
)
from lineup import optimal_starters
from top_scorers import eligible_positions, lineup_slots, on_nfl_roster, roster_player_ids


YEARS_AHEAD = 5
AGE_TERMS = (0, 1, 2)  # Candidate age polynomials; held-out seasons choose among them.
PROJECTION_NOTE = (
    "Projections come from past players in the same situation, using league-scored seasons. "
    "Production share is a season's points divided by the average total in the position's starter "
    "range (top league starters, including ties). An average starter's season is 1.00. Per-game rate "
    "compares points per scoring game the same way. For each "
    "season ahead, we fit production directly on historical examples that many seasons later, "
    "from production share, per-game rate and age. Which of these help, and whether age enters as a "
    "line or a curve, is chosen by which predicts held-out seasons best. Players who missed time, retired or lost their job count as zero, "
    "so projections already include those risks. Players start from their last season with "
    f"{MIN_SEASON_GAMES}+ scoring games. We compare them with past players who had the same number "
    "of seasons since without reaching that. Players who never have start from NFL draft capital "
    "and draft age, compared with past draft classes the same number of seasons after their draft. Value is "
    "100 × projected share × the share of value kept after the Dynasty Values waiver discount. "
    f"Seasons with fewer than {MIN_AGE_SAMPLES} comparable historical examples aren't projected."
)


class Model(NamedTuple):
    coef: tuple
    leads: int  # Leading features used, in order.
    degree: int  # Age polynomial terms; 0 ignores age.
    center: float
    ages: tuple | None
    samples: int

    def predict(self, lead, age=None):
        terms = list(lead[:self.leads])
        if self.degree:
            # Hold the age effect constant beyond the ages seen in the data.
            offset = min(max(age, self.ages[0]), self.ages[1]) - self.center
            terms += [offset ** power for power in range(1, self.degree + 1)]
        return self.coef[0] + sum(c * v for c, v in zip(self.coef[1:], terms))


class Projection(NamedTuple):
    value: float
    share: float
    chance: float | None
    position: str


def fit_model(rows, degree=0, leads=1):
    """Least squares on (lead features, age, target) rows. None without enough historical examples."""
    if degree:
        rows = [row for row in rows if row[1] is not None]
    if len(rows) < MIN_AGE_SAMPLES:
        return None
    lead = np.array([row[0][:leads] for row in rows], dtype=float).reshape(len(rows), leads)
    target = np.array([row[2] for row in rows], dtype=float)
    columns = [np.ones(len(rows)), *lead.T]
    center, ages = 0.0, None
    if degree:
        age = np.array([row[1] for row in rows], dtype=float)
        center, ages = float(age.mean()), (float(age.min()), float(age.max()))
        columns += [(age - center) ** power for power in range(1, degree + 1)]
    design = np.column_stack(columns)
    coef, _, rank, _ = np.linalg.lstsq(design, target, rcond=None)
    if rank < design.shape[1]:
        return None
    return Model(tuple(float(c) for c in coef), leads, degree, center, ages, len(rows))


def select_model(rows, aged=True):
    """Choose features by leave-one-base-season-out squared error. Rows: (base, lead features, age, target).

    Only the first lead feature is always used. Without seasons to hold out, nothing else is assumed to help.
    """
    usable = [row for row in rows if row[2] is not None] if aged else rows
    seasons = sorted({row[0] for row in usable})
    width = len(rows[0][1]) if rows else 1
    options = [(leads, degree) for degree in (AGE_TERMS if aged else (0,)) for leads in range(1, width + 1)]
    best, best_error = (1, 0), None
    for leads, degree in options:
        errors = []
        for season in seasons:
            model = fit_model([row[1:] for row in usable if row[0] != season], degree, leads)
            if model is None:
                errors = []
                break
            errors += [
                (model.predict(lead, age) - target) ** 2 for base, lead, age, target in usable if base == season
            ]
        # Simpler options come first and win ties.
        if errors and (best_error is None or np.mean(errors) < best_error):
            best, best_error = (leads, degree), float(np.mean(errors))
    leads, degree = best
    # Without age terms, players of unknown age still count.
    return fit_model([row[1:] for row in (usable if degree else rows)], degree, leads)


def season_shares(weeks, positions, counts, benchmarks=None):
    """Season totals, and points per scoring game, relative to the average of each position's starter
    range by season total, including ties."""
    totals = season_games(weeks)
    games = {pid: count for pid, (_, count) in totals.items()}
    shares, rates, starters = {}, {}, {}
    for pos, limit in counts.items():
        scores = {pid: round(totals[pid][0], 2) for pid in totals if pos in positions.get(pid, ())}
        ranked = sorted((score for score in scores.values() if score > 0), reverse=True)
        if not ranked:
            continue
        cutoff = ranked[:limit][-1]
        peers = [score for score in ranked if score >= cutoff]
        average = sum(peers) / len(peers)
        if benchmarks is not None:
            benchmarks[pos] = average
        shares[pos] = {pid: score / average for pid, score in scores.items()}
        starters[pos] = {pid for pid, score in scores.items() if score >= cutoff}
        pace = sum(totals[pid][0] / totals[pid][1] for pid in starters[pos]) / len(starters[pos])
        rates[pos] = {pid: totals[pid][0] / totals[pid][1] / pace for pid in scores}
    return games, shares, rates, starters


def describe(kind, model):
    """Sample size and the features held-out seasons chose."""
    if not model:
        return None
    lead = "draft capital" if kind == "rookie" else ("season share", "share + per game")[model.leads - 1]
    age = ("", " + age", " + age curve")[model.degree]
    return f"{model.samples} ({lead}{age})"


class Outlook:
    """Project each player from what's settled now, using only historical players in the same situation."""

    def __init__(self, players, slots, team_count, data, keep):
        self.positions = league_positions(players, slots)
        # Former players train the models; only players on NFL rosters are projected.
        self.pool = {pid for pid in self.positions if on_nfl_roster(players[pid])}
        self.names = {pid: players[pid]["name"] for pid in self.positions}
        counts = starter_counts(slots, team_count, {pos for group in self.positions.values() for pos in group})
        self.counts = counts
        self.data = data
        self.season, self.keep, self.remaining, self.profiles = data.season, keep, data.remaining, data.profiles
        self.ages = {}
        for pid in self.positions:
            age = players[pid].get("age") or (data.profiles[pid].age if pid in data.profiles else None)
            if age:
                self.ages[pid] = age

        seasons = {year: weeks for year, weeks in data.history.items() if weeks}
        finished = bool(data.current) and data.remaining == 0
        if finished:
            seasons[data.season] = data.current
        self.games, self.shares, self.rates, self.starters = {}, {}, {}, {}
        self.benchmarks = defaultdict(dict)
        for year, weeks in seasons.items():
            self.games[year], self.shares[year], self.rates[year], self.starters[year] = season_shares(
                weeks, self.positions, counts, self.benchmarks[year]
            )
        self.live = None
        self.partial_games = defaultdict(int)
        if data.current and not finished:
            self.live = season_shares(data.current, self.positions, counts, self.benchmarks[data.season])
            for week, scores in zip(data.current_weeks, data.current):
                if week in data.partial_weeks:
                    for pid, score in scores.items():
                        if score:
                            self.partial_games[pid] += 1
        first = data.season + 1 if data.current else data.season
        self.targets = list(range(first, first + YEARS_AHEAD))

        self.drafted = defaultdict(list)
        for pid, profile in data.profiles.items():
            if profile.year and pid in self.positions:
                for pos in self.positions[pid]:
                    self.drafted[pos].append((pid, profile.year, draft_capital(profile.pick)))
        self._examples, self._models = {}, {}

    def age_at(self, pid, year):
        return self.ages[pid] - (self.season - year) if pid in self.ages else None

    def production(self, pid, year, points=None):
        """Realized starter-relative value, in the same units as projected lineup value."""
        values = []
        for pos in self.positions.get(pid, ()):
            if pos in self.benchmarks[year]:
                if points is None:
                    share = self.shares[year][pos].get(pid, 0)
                else:
                    share = points / self.benchmarks[year][pos]
                values.append(100 * max(0, share) * self.keep.get(pos, 1))
        return max(values, default=None)

    def produced(self, pid, year):
        return self.games[year].get(pid, 0) >= MIN_SEASON_GAMES

    def examples(self, kind, pos, gap, horizon):
        """(base season, lead features, age, share target, produced target) for every comparable case.

        Veterans start from their last season with 4+ scoring games, led by production share and
        per-game rate. A draft
        class starts the season before its rookie year, led by draft capital, with age in the draft
        year. Each later settled season without 4+ scoring games must match too.
        """
        key = kind, pos, gap, horizon
        if key not in self._examples:
            if kind == "veteran":
                starts = [
                    (year, pid, (share, self.rates[year][pos][pid]), self.age_at(pid, year))
                    for year in self.games for pid, share in self.shares[year].get(pos, {}).items()
                    if self.produced(pid, year)
                ]
            else:
                starts = [
                    (year - 1, pid, (capital,), self.age_at(pid, year)) for pid, year, capital in self.drafted[pos]
                ]
            rows = []
            for base, pid, lead, age in starts:
                settled = range(base + 1, base + gap + 1)
                target = base + horizon
                if pos not in self.shares.get(target, {}) or any(
                    pos not in self.shares.get(year, {}) or self.produced(pid, year) for year in settled
                ):
                    continue
                share = self.shares[target][pos].get(pid, 0)
                rows.append((base, lead, age, share, float(self.produced(pid, target))))
            self._examples[key] = rows
        return self._examples[key]

    def model(self, kind, pos, gap, horizon, target, aged):
        key = kind, pos, gap, horizon, target, aged
        if key not in self._models:
            index = 3 if target == "share" else 4
            rows = [(row[0], row[1], row[2], row[index]) for row in self.examples(kind, pos, gap, horizon)]
            self._models[key] = select_model(rows, aged)
        return self._models[key]

    def predict(self, kind, pos, gap, horizon, target, lead, age):
        model = self.model(kind, pos, gap, horizon, target, age is not None)
        return None if model is None else model.predict(lead, age)

    def known(self, pid):
        """Seasons whose outcome is settled for this player."""
        seasons = {year: (self.games[year].get(pid, 0), self.shares[year], self.rates[year]) for year in self.games}
        if self.live:
            games, shares, rates, _ = self.live
            played = games.get(pid, 0)
            # An in-progress season counts once a player reaches 4 scoring games or no longer can.
            if played >= MIN_SEASON_GAMES or (
                self.remaining is not None and played + self.remaining - self.partial_games[pid] < MIN_SEASON_GAMES
            ):
                seasons[self.season] = (played, shares, rates)
        return seasons

    def state(self, pid):
        """(kind, base season, settled seasons since, {position: (lead, age)}), or None if unknown."""
        seasons = self.known(pid)
        last = max(seasons, default=self.targets[0] - 1)
        producing = [year for year, (games, *_) in seasons.items() if games >= MIN_SEASON_GAMES]
        if producing:
            base = max(producing)
            _, shares, rates = seasons[base]
            age = self.age_at(pid, base)
            features = {
                pos: ((shares.get(pos, {}).get(pid, 0), rates.get(pos, {}).get(pid, 0)), age)
                for pos in self.positions[pid]
            }
            return "veteran", base, last - base, features
        profile = self.profiles.get(pid)
        if profile and profile.year:
            base = profile.year - 1
            lead = (draft_capital(profile.pick),), self.age_at(pid, profile.year)
            return "rookie", base, max(0, last - base), dict.fromkeys(self.positions[pid], lead)
        return None

    def project(self, pid):
        """{season: Projection} at each player's best position, for seasons with fitted evidence."""
        state = self.state(pid) if pid in self.pool else None
        if not state:
            return {}
        kind, base, gap, features = state
        results = {}
        for year in self.targets:
            options = []
            for pos, (lead, age) in features.items():
                share = self.predict(kind, pos, gap, year - base, "share", lead, age)
                if share is None:
                    continue
                share = max(0.0, share)
                chance = self.predict(kind, pos, gap, year - base, "produced", lead, age)
                chance = None if chance is None else min(max(chance, 0.0), 1.0)
                options.append(Projection(100 * share * self.keep.get(pos, 1), share, chance, pos))
            if options:
                results[year] = max(options, key=lambda option: (option.value, option.share))
        return results

    def evidence(self, kind="veteran"):
        """Historical examples, and the age terms chosen, behind each position's projections with nothing missed."""
        rows = []
        for pos in sorted(self.counts):
            row = {"Position": pos}
            for horizon in range(1, YEARS_AHEAD + 1):
                model = self.model(kind, pos, 0, horizon, "share", True)
                label = f"Year {horizon}" if kind == "rookie" else f"{horizon} season{'s' if horizon > 1 else ''} ahead"
                row[label] = describe(kind, model)
            rows.append(row)
        return pd.DataFrame(rows)

    def backtest(self, pos, by_season=False):
        """Next-season error using only seasons finished before each prediction, vs. assuming no change."""
        rows = self.examples("veteran", pos, 0, 1)
        results = []
        for year in sorted({row[0] for row in rows}):
            model_errors, naive_errors = [], []
            train = [row[:4] for row in rows if row[0] < year]
            aged, plain = select_model(train), select_model(train, aged=False)
            for _, lead, age, actual, _ in (row for row in rows if row[0] == year):
                model = aged if age is not None else plain
                if model is None:
                    continue
                model_errors.append(abs(max(0.0, model.predict(lead, age)) - actual))
                naive_errors.append(abs(lead[0] - actual))
            if model_errors:
                results.append({"Season": str(year + 1), "Predictions": len(model_errors),
                                "Projection error": float(np.mean(model_errors)),
                                "No-change error": float(np.mean(naive_errors))})
        if not results:
            return None
        count = sum(row["Predictions"] for row in results)
        errors = [sum(row[key] * row["Predictions"] for row in results) / count
                  for key in ("Projection error", "No-change error")]
        return (count, *errors, results) if by_season else (count, *errors)

    def retention(self, pos, by_season=False):
        """Share of players with 4+ scoring games who repeat it, and who reach starter range, next season."""
        counts = defaultdict(lambda: [0, 0, 0])
        for year in self.games:
            if pos not in self.starters.get(year + 1, {}):
                continue
            following = self.starters[year + 1].get(pos, set())
            for pid in self.shares[year].get(pos, {}):
                age = self.age_at(pid, year)
                if (not by_season and age is None) or not self.produced(pid, year):
                    continue
                count = counts[year if by_season else age]
                count[0] += 1
                count[1] += self.produced(pid, year + 1)
                count[2] += pid in following
        return pd.DataFrame([
            {"Season" if by_season else "Age": key, "Player-seasons": n,
             "Produced again": produced / n, "Starter range next season": starter / n}
            for key, (n, produced, starter) in sorted(counts.items())
        ])


def best_lineup(slots, positions, values, roster):
    ids = sorted(pid for pid in roster if pid in positions and pid in values)
    return optimal_starters(
        lineup_slots(slots), {pid: {"positions": positions[pid]} for pid in ids}, {pid: values[pid] for pid in ids}
    )


def lineup_value(slots, positions, values, roster):
    return sum(values[pid] for pid in best_lineup(slots, positions, values, roster) if pid)


def ranking_positions(rankings):
    return {pid: pos.split("/") for pid, pos in rankings["Pos"].items()}


def power_rankings(rosters, slots, rankings):
    """Each team's best starting lineup by dynasty value, with bench value and positional breakdown."""
    values = rankings["Dynasty value"].astype(float).to_dict()
    positions = ranking_positions(rankings)
    order = [
        pos for pos in dict.fromkeys(p for slot in lineup_slots(slots) for p in eligible_positions(slot))
        if pos in set(rankings["Best pos"])
    ]
    rows, lineups = [], {}
    for roster in rosters:
        owned = roster_player_ids(roster) & values.keys()
        picks = best_lineup(slots, positions, values, owned)
        lineups[roster["roster_id"]] = picks
        starters = [pid for pid in picks if pid]
        aged = [(values[pid], rankings.at[pid, "Age"]) for pid in starters if pd.notna(rankings.at[pid, "Age"])]
        weight = sum(value for value, _ in aged)
        row = {
            "Roster": roster["roster_id"],
            "Starting value": round(sum(values[pid] for pid in starters), 2),
            "Bench value": round(sum(values[pid] for pid in owned - set(starters)), 2),
            "Starter age": round(sum(value * age for value, age in aged) / weight, 1) if weight else None,
            **dict.fromkeys(order, 0.0),
        }
        for pid in starters:
            row[rankings.at[pid, "Best pos"]] += values[pid]
        rows.append({key: round(value, 2) if isinstance(value, float) else value for key, value in row.items()})
    table = pd.DataFrame(rows).sort_values("Starting value", ascending=False, kind="stable")
    table.insert(0, "Rank", table["Starting value"].rank(method="min", ascending=False).astype(int))
    return table, lineups


def season_values(projections, year):
    return {pid: projected[year].value for pid, projected in projections.items() if year in projected}


def portfolios(rosters, capital):
    owned = {roster["roster_id"]: roster_player_ids(roster) for roster in rosters}
    if capital:
        for key, owner in capital.owners.items():
            owned[owner].add(key)
    return owned


def player_forecasts(owned, outlook, capital):
    ids = set().union(*owned.values())
    if capital:
        ids.difference_update(capital.picks)
    return {pid: outlook.project(pid) for pid in ids}


def forecast_years(owned, projections, capital):
    years = {year for forecast in projections.values() for year in forecast}
    if capital:
        years.update(year for ids in owned.values() for key in ids for year in capital.forecasts.get(key, {}))
    return sorted(years)


def contention(rosters, slots, outlook, capital=None):
    """Re-optimize each future lineup as the team's rookie classes arrive."""
    owned = portfolios(rosters, capital)
    players = player_forecasts(owned, outlook, capital)
    years = forecast_years(owned, players, capital)
    rows = {rid: {"Roster": rid} for rid in owned}
    for year in years:
        values = season_values(players, year)
        for rid, assets in owned.items():
            value = (capital.lineup(slots, outlook.positions, values, assets, year) if capital
                     else lineup_value(slots, outlook.positions, values, assets))
            rows[rid][str(year)] = round(value, 2)
    return pd.DataFrame(rows.values()), years, players


def evaluate_trade(rosters, slots, rankings, outlook, first, second, gives, gets, capital=None, needs=None):
    """Best-lineup value for both teams before and after, now and in each projected season."""
    owned = needs.owned if needs else portfolios(rosters, capital)
    gives, gets = set(gives), set(gets)
    if first == second or not gives <= owned[first] or not gets <= owned[second]:
        raise ValueError("Choose two different teams and only assets they currently own.")
    before = {first: owned[first], second: owned[second]}
    after = {first: (owned[first] - gives) | gets, second: (owned[second] - gets) | gives}
    projections = needs.projections if needs else player_forecasts(before, outlook, capital)
    periods = needs.values if needs else [None, *forecast_years(before, projections, capital)]
    rows = []
    for year in periods:
        values = season_values(projections, year) if year else rankings["Dynasty value"].astype(float).to_dict()
        positions = outlook.positions if year else ranking_positions(rankings)

        def value(assets):
            if year and capital:
                return capital.lineup(slots, positions, values, assets, year)
            return lineup_value(slots, positions, values, assets)

        for team in (first, second):
            extra = {}
            if needs:
                updated = needs.lineup(after[team], year)
                was = round(sum(needs.before[year][team].values()), 2)
                now = round(sum(updated.values()), 2)
                relief = sum(row["Weighted relief"] for row in needs.period_changes(team, updated, year))
                extra["Gap relief"] = round(relief, 2)
            else:
                was, now = round(value(before[team]), 2), round(value(after[team]), 2)
            rows.append({
                "Roster": team, "Season": str(year) if year else "Now", "Before": was,
                "After": now, "Change": round(now - was, 2), **extra,
            })
    return pd.DataFrame(rows), projections


def market(outlook, rosters):
    """Recent production versus the historically expected next season for rostered producers."""
    owners = {pid: roster["roster_id"] for roster in rosters for pid in roster_player_ids(roster)}
    year = outlook.targets[0]
    rows = []
    for pid, owner in owners.items():
        state = outlook.state(pid) if pid in outlook.pool else None
        # Only players whose latest settled season had 4+ scoring games have recent production.
        if not state or state[0] != "veteran" or state[2]:
            continue
        projection = outlook.project(pid).get(year)
        if not projection:
            continue
        recent = max(0.0, state[3][projection.position][0][0])
        keep = outlook.keep.get(projection.position, 1)
        rows.append({
            "Player ID": pid, "Player": outlook.names[pid], "Pos": projection.position, "Roster": owner,
            "Age": outlook.ages.get(pid), "Base season": state[1],
            "Recent share": round(recent, 3), f"{year} share": round(projection.share, 3),
            "Chance to produce": projection.chance,
            "Recent value": round(100 * recent * keep, 2), f"{year} value": round(projection.value, 2),
            "Change": round(projection.value - 100 * recent * keep, 2),
        })
    return pd.DataFrame(rows).set_index("Player ID") if rows else pd.DataFrame(), year
