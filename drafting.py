"""Cross-draft comparisons within the same class and round."""

from collections import Counter, defaultdict
from statistics import mean

import pandas as pd


def mix(positions):
    counts = Counter(pos for pos in positions if pos)
    return ", ".join(f"{pos} {count}" for pos, count in counts.most_common()) or None


def average(values):
    known = [v for v in values if pd.notna(v)]
    return mean(known) if known else None


def draft_trends(reports):
    """Pair each selection with other managers' picks in its own round, not other seasons."""
    names, selections, league = {}, defaultdict(list), []
    for draft, picks in sorted(reports, key=lambda item: item[0].year):
        managers = draft.managers or {}
        for rid, label in draft.labels.items():
            manager = managers.get(rid, f"roster:{rid}")
            names[manager] = label
        league.append({
            "Season": draft.year, "Draft": "Rookie" if draft.rookie else "Other",
            "Picks": len(picks), "Avg age": average(picks["Draft age"]),
            "Round 1": mix(picks.loc[picks["Round"] == 1, "Position"]),
            "All rounds": mix(picks["Position"]), "Return per pick": average(picks["Total"]),
        })
        for _, group in picks.groupby("Round"):
            rows = group.to_dict("records")
            for pick in rows:
                rid = pick["Roster"]
                if pd.isna(rid):
                    continue
                manager = managers.get(rid, f"roster:{int(rid)}")
                names.setdefault(manager, pick["Team"])
                peers = [p for p in rows if pd.notna(p["Roster"]) and p["Roster"] != rid]
                row = {**pick, "Season": draft.year, "Draft": draft.draft_id}
                for field in ("Total", "Realized", "Draft age"):
                    baseline = average(p[field] for p in peers)
                    row[f"{field} edge"] = (pick[field] - baseline
                                            if baseline is not None and pd.notna(pick[field]) else None)
                row["Peers"] = [p["Position"] for p in peers if p["Position"]]
                selections[manager].append(row)

    skill, seasons, strategies = [], [], []
    for manager, name in names.items():
        rows = selections[manager]
        by_year = defaultdict(list)
        for row in rows:
            by_year[row["Season"]].append(row)
        history = []
        for year, group in sorted(by_year.items()):
            record = {"Team": name, "Season": year, **performance(group),
                      "Round 1": mix(r["Position"] for r in group if r["Round"] == 1),
                      "All rounds": mix(r["Position"] for r in group), "Avg age": average(r["Draft age"] for r in group)}
            seasons.append(record)
            if record["Compared"]:
                history.append(record["Return edge"])
        skill.append({
            "Team": name, "Drafts": len({row["Draft"] for row in rows}), **performance(rows),
            "Change in edge": history[-1] - history[0] if len(history) > 1 else None,
        })
        strategies.append({"Team": name, **strategy(rows)})
    return (
        pd.DataFrame(skill).sort_values("Return edge", ascending=False, kind="stable").round(2),
        pd.DataFrame(seasons).round(2), pd.DataFrame(league).round(2), pd.DataFrame(strategies).round(2),
    )


def performance(rows):
    edges = [r["Total edge"] for r in rows if r["Total edge"] is not None]
    return {
        "Picks": len(rows), "Compared": len(edges),
        "Above peers %": 100 * sum(edge > 0 for edge in edges) / len(edges) if edges else None,
        "Realized edge": average(r["Realized edge"] for r in rows),
        "Return edge": average(edges),
    }


def strategy(rows):
    # Compare the actual mix with the expected mix given this team's specific rounds.
    excess = Counter()
    comparisons = 0
    for row in rows:
        if row["Position"] and row["Peers"]:
            comparisons += 1
            excess[row["Position"]] += 1
            for pos in row["Peers"]:
                excess[pos] -= 1 / len(row["Peers"])
    signals = []
    if comparisons:
        peak = round(max(excess.values()), 8)
        if peak > 0:
            favored = "/".join(sorted(pos for pos, value in excess.items() if round(value, 8) == peak))
            signals.append(f"Leans {favored} (+{100 * peak / comparisons:.1f} pp)")
    age = average(r["Draft age edge"] for r in rows)
    if age is not None and round(age, 1):
        signals.append(f"{abs(age):.1f} years {'younger' if age < 0 else 'older'} than peers")
    return {
        "Picks": len(rows), "Position comparisons": comparisons,
        "Round 1": mix(r["Position"] for r in rows if r["Round"] == 1),
        "All rounds": mix(r["Position"] for r in rows),
        "Avg age": average(r["Draft age"] for r in rows),
        "Implied strategy": "; ".join(signals) or ("No relative lean" if comparisons else "Not enough history"),
    }
