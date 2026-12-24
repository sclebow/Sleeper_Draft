"""Fantasy draft capital: ownership, historical rookie returns and lineup impact."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise
from random import Random
from statistics import mean
from typing import NamedTuple

from dynasty import draft_capital
from outlook import lineup_value


class Pick(NamedTuple):
    year: int
    round: int
    original: int

    @property
    def key(self):
        return f"pick:{self.year}:{self.round}:{self.original}"

    def label(self, labels):
        original = labels.get(self.original, f"Roster {self.original}")
        return f"{self.year} R{self.round} ({original})"


@dataclass
class Draft:
    year: int
    draft_id: str
    labels: dict
    selections: list
    originals: dict
    rookie: bool
    complete: bool
    managers: dict | None = None
    started: int | None = None
    last_pick: int | None = None

    def pick(self, row):
        # The drafting roster can differ from the roster whose slot was traded.
        original = self.originals.get(int(row.get("draft_slot") or 0))
        if original is not None:
            return Pick(self.year, int(row["round"]), original)
        return None


def inventory(league, rosters, drafts, transfers, targets):
    """Assign each unspent pick once, including the original picks absent from traded_picks."""
    rounds = league["settings"]["draft_rounds"]
    ids = {team["roster_id"] for team in rosters}
    owners = {
        Pick(int(t["season"]), int(t["round"]), int(t["roster_id"])): int(t["owner_id"])
        for t in transfers
    }
    finished = {draft.year for draft in drafts if draft.complete and draft.rookie}
    spent = {draft.pick(row) for draft in drafts if draft.rookie and not draft.complete for row in draft.selections}
    if None in spent:
        raise ValueError("Cannot identify all original slots in the ongoing draft.")
    pending = {draft.year for draft in drafts if draft.rookie and not draft.complete}
    result = {}
    for year in targets:
        if year in finished:
            continue
        if year == int(league["season"]) and year not in pending and league.get("status") != "pre_draft":
            continue
        for number in range(1, rounds + 1):
            for original in sorted(ids):
                pick = Pick(year, number, original)
                if pick in spent:
                    continue
                owner = owners.get(pick, original)
                if owner not in ids:
                    raise ValueError(f"Unknown owner for {pick.key}.")
                result[pick] = owner
    return result


def rookie_prior(outlook, pid, offset):
    """Pre-draft expectation using the same historically fitted NFL draft cohorts as Outlook."""
    profile = outlook.profiles.get(pid)
    if not profile or not profile.year:
        return None
    age = outlook.age_at(pid, profile.year)
    values = []
    for pos in outlook.positions.get(pid, ()):
        share = outlook.predict("rookie", pos, 0, offset + 1, "share", (draft_capital(profile.pick),), age)
        if share is not None:
            values.append(100 * max(0, share) * outlook.keep.get(pos, 1))
    return max(values, default=None)


def rookie_rounds(drafts, outlook, teams, rounds):
    cohorts = defaultdict(list)
    for draft in drafts:
        if draft.complete and draft.rookie:
            for row in draft.selections:
                cohorts[int(row["round"])].append((draft.year, row["player_id"]))
    if cohorts:
        return cohorts, "Completed rookie drafts in this league"

    # A startup has no rookie ADP. Form league-sized rounds by pre-draft expectations,
    # not by sorting rookies on their eventual results or equating NFL and fantasy slots.
    classes = defaultdict(list)
    for pid, profile in outlook.profiles.items():
        if profile.year in outlook.games and profile.pick and pid in outlook.positions:
            estimates = [rookie_prior(outlook, pid, i) for i in range(len(outlook.targets))]
            if any(value is not None for value in estimates):
                classes[profile.year].append((sum(value for value in estimates if value is not None), pid))
    for year, group in classes.items():
        for index, (_, pid) in enumerate(sorted(group, reverse=True)[:teams * rounds]):
            cohorts[1 + index // teams].append((year, pid))
    return cohorts, "No completed rookie draft: historical NFL classes grouped by modeled pre-draft value"


class Capital:
    """Empirical outcomes by fantasy round and seasons since selection."""

    def __init__(self, outlook, drafts, teams, rounds, owners):
        self.picks = {pick.key: pick for pick in owners}
        self.owners = {pick.key: owner for pick, owner in owners.items()}
        self.targets = outlook.targets
        self.samples, self.evidence = {}, []
        cohorts, self.source = rookie_rounds(drafts, outlook, teams, rounds)
        for number, selections in sorted(cohorts.items()):
            for offset in range(len(self.targets)):
                results = []
                for year, pid in selections:
                    if year + offset in outlook.games:
                        value = outlook.production(pid, year + offset)
                        if value is not None:
                            results.append((outlook.positions[pid], value))
                basis = "Completed seasons"
                if not results:
                    basis = "NFL rookie model"
                    for _, pid in selections:
                        value = rookie_prior(outlook, pid, offset)
                        if value is not None:
                            results.append((outlook.positions[pid], value))
                if results:
                    self.samples[number, offset] = results
                    self.evidence.append({
                        "Round": number, "Career year": offset + 1, "Basis": basis,
                        "Samples": len(results), "Avg value": round(mean(v for _, v in results), 2),
                    })
        self.forecasts = {key: self.forecast(pick) for key, pick in self.picks.items()}

    def forecast(self, pick):
        return {
            year: mean(value for _, value in results)
            for year in self.targets if year >= pick.year
            if (results := self.samples.get((pick.round, year - pick.year)))
        }

    def lineup(self, slots, positions, values, assets, year):
        """Replay past picks in eligible slots; only count a pick if it cracks the lineup."""
        return sum(
            weight * lineup_value(slots, players, scores, players)
            for weight, players, scores in self.scenarios(positions, values, assets, year)
        )

    def scenarios(self, positions, values, assets, year):
        """Yield the same weighted rookie outcomes for team needs and lineup totals."""
        picks = (self.picks[key] for key in assets if key in self.picks)
        counts = Counter((p.round, year - p.year) for p in picks if (p.round, year - p.year) in self.samples)
        players = {pid: positions[pid] for pid in assets if pid in values and pid in positions}
        scores = {pid: values[pid] for pid in players}
        # Keep the same outcomes for unchanged picks on both sides of a trade.
        # Rotate within a round so multiple picks don't replay the same selection.
        draws = []
        breaks = {0, 1}
        for key, count in sorted(counts.items()):
            pool = self.samples[key]
            shuffled = Random(str(key)).sample(pool, len(pool))
            breaks.update(i / len(pool) for i in range(1, len(pool)))
            for i in range(count):
                draws.append((shuffled, i))

        # Unequal cohort sizes: split at each sample boundary so every outcome
        # gets exactly 1 / cohort size of the weight, even in a small league.
        for low, high in pairwise(sorted(breaks)):
            midpoint = (low + high) / 2
            for index, (pool, shift) in enumerate(draws):
                sample = pool[(int(midpoint * len(pool)) + shift) % len(pool)]
                players[f"rookie:{index}"], scores[f"rookie:{index}"] = sample
            yield high - low, players, scores
