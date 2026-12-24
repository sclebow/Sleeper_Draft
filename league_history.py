"""Sleeper league renewals, draft selections, traded picks and transaction history."""

import requests
import streamlit as st

from picks import Capital, Draft, inventory
from season_data import get_league, roster_labels
from top_scorers import LAST_REGULAR_SEASON_WEEK, fetch_records


@st.cache_data(ttl=300, show_spinner=False)
def records(path):
    return fetch_records(path)


def league_seasons(league, rosters, users):
    seasons = []
    seen = set()
    while league.get("league_id") not in seen:
        seasons.append((league, rosters, users))
        seen.add(league.get("league_id"))
        previous = league.get("previous_league_id")
        if not previous or previous == "0" or previous in seen:
            break
        try:
            league, rosters, users = get_league(previous)
            if not league or not rosters or users is None:
                raise ValueError(f"Missing league details for {previous}.")
        except (requests.RequestException, ValueError) as error:
            st.warning(f"Could not load earlier league seasons: {error}")
            break
    return seasons


def load_drafts(seasons):
    drafts = {}
    for league, rosters, users in seasons:
        labels = roster_labels(rosters, users)
        by_user = {r["owner_id"]: r["roster_id"] for r in rosters if r.get("owner_id")}
        for info in records(f"league/{league['league_id']}/drafts"):
            draft_id = info["draft_id"]
            if draft_id in drafts:
                continue
            year = int(info.get("season") or league["season"])
            complete = info.get("status") == "complete"
            picks = [] if info.get("status") == "pre_draft" else records(f"draft/{draft_id}/picks")
            for row in picks:
                if not row.get("roster_id"):
                    row["roster_id"] = by_user.get(row.get("picked_by"))
                if not row.get("player_id") or not row.get("round") or not row.get("pick_no"):
                    raise ValueError(f"Incomplete selection returned for draft {draft_id}.")
            originals = {int(slot): int(rid) for slot, rid in (info.get("slot_to_roster_id") or {}).items() if rid}
            for user, slot in (info.get("draft_order") or {}).items():
                if user in by_user:
                    originals.setdefault(int(slot), by_user[user])
            settings = info.get("settings") or {}
            # Older mixed-pool dynasty drafts may also be annual rookie-length drafts.
            rounds = settings.get("rounds") or max((p["round"] for p in picks), default=0)
            annual = 0 < int(rounds) <= int((league.get("settings") or {}).get("draft_rounds") or 0)
            pool = str(settings.get("player_type", 0))
            rookie = info.get("type") != "auction" and (pool == "1" or (pool == "0" and annual))
            managers = {rid: user for user, rid in by_user.items()}
            drafts[draft_id] = Draft(year, draft_id, labels, picks, originals, rookie, complete,
                                     managers, info.get("start_time"), info.get("last_picked"))
    return sorted(drafts.values(), key=lambda draft: draft.year, reverse=True)


def load_capital(league, rosters, users, outlook):
    rounds = (league.get("settings") or {}).get("draft_rounds")
    if not rounds or not league.get("league_id"):
        st.warning("No draft rounds available. Showing player-only projections.")
        return None
    try:
        with st.spinner("Pricing rookie picks from league history..."):
            drafts = load_drafts(league_seasons(league, rosters, users))
            transfers = records(f"league/{league['league_id']}/traded_picks")
            owners = inventory(league, rosters, drafts, transfers, outlook.targets)
            capital = Capital(outlook, drafts, len(rosters), rounds, owners)
    except (requests.RequestException, ValueError) as error:
        st.warning(f"Draft capital unavailable. Showing player-only projections: {error}")
        return None
    if not capital.samples:
        st.warning("No rookie outcomes available to value picks. Showing player-only projections.")
        return None
    if any(not forecast for forecast in capital.forecasts.values()):
        st.warning("Some picks lack comparable history and are excluded from projections and suggestions.")
    return capital


def completed_transactions(league_id):
    transactions = {}
    for week in range(1, LAST_REGULAR_SEASON_WEEK + 1):
        for row in records(f"league/{league_id}/transactions/{week}"):
            if row.get("status") == "complete":
                transactions.setdefault(row["transaction_id"], {**row, "leg": row.get("leg", week)})
    rows = list(transactions.values())
    if all(row.get("status_updated") or row.get("created") for row in rows):
        return sorted(rows, key=lambda row: row.get("status_updated") or row["created"], reverse=True)
    return sorted(rows, key=lambda row: (int(row.get("leg") or 0), row.get("status_updated") or row.get("created") or 0),
                  reverse=True)


def load_trades(league_id):
    return [row for row in completed_transactions(league_id) if row["type"] == "trade"]
