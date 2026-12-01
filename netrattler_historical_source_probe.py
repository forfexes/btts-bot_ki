"""Bounded, read-only historical source probe. No database, Telegram or artifact writes.

OddsPapi v4 documented historical feed:
https://oddspapi.io/en/docs/get-historical-odds
Footiqo: manual licensed files only, no automated download.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

import netrattler_oddspapi as op

BOOKS = ("22bet", "1xbet", "pinnacle")
BASE = "https://api.oddspapi.io/v4"


def instant(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("timezone missing")
    return d.astimezone(timezone.utc)


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def valid_fixture(fx):
    if not isinstance(fx, dict):
        return False
    try:
        return (fx.get("sportId") == 10 and fx.get("statusId") == 2
                and fx.get("hasOdds") is True
                and isinstance(fx.get("fixtureId"), str)
                and re.fullmatch(r"id[0-9]+", fx["fixtureId"]) is not None
                and instant(fx.get("startTime")) < datetime.now(timezone.utc))
    except (ValueError, TypeError):
        return False


def parse_history(fixture, payload, books=BOOKS):
    """Keep provider IDs and all observed states; never infer a missing quote."""
    if not valid_fixture(fixture):
        raise ValueError("fixture must be confirmed finished football")
    fid = fixture["fixtureId"]
    if not isinstance(payload, dict) or payload.get("fixtureId") != fid:
        raise ValueError("history fixture mismatch")
    bookmakers = payload.get("bookmakers")
    if not isinstance(bookmakers, dict):
        raise ValueError("historical response shape missing")
    start = instant(fixture.get("trueStartTime") or fixture["startTime"])
    rows = {}
    invalid = duplicates = 0
    for book, block in bookmakers.items():
        if book not in books:
            continue
        if not isinstance(block, dict) or not isinstance(block.get("markets"), dict):
            invalid += 1
            continue
        for market, market_data in block["markets"].items():
            if not isinstance(market_data, dict) or not isinstance(market_data.get("outcomes"), dict):
                invalid += 1
                continue
            for outcome, outcome_data in market_data["outcomes"].items():
                if not isinstance(outcome_data, dict) or not isinstance(outcome_data.get("players"), dict):
                    invalid += 1
                    continue
                for player, snaps in outcome_data["players"].items():
                    if not isinstance(snaps, list):
                        invalid += 1
                        continue
                    for s in snaps:
                        try:
                            if not isinstance(s, dict) or type(s.get("active")) is not bool:
                                raise ValueError("invalid status")
                            dt = instant(s.get("createdAt"))
                            if isinstance(s.get("price"), bool):
                                raise ValueError("invalid price")
                            price = Decimal(str(s["price"]))
                            if not price.is_finite() or price <= 1:
                                raise ValueError("invalid price")
                            row = {"source": "oddspapi", "fixture_id": fid, "bookmaker": book,
                                   "market_id": str(market), "outcome_id": str(outcome),
                                   "player_id": str(player), "observed_at": dt.isoformat(),
                                   "price": str(price.normalize()), "active": s["active"],
                                   "pre_match": dt < start, "snapshot": s}
                            key = hashlib.sha256(canonical_json(row).encode()).hexdigest()
                        except (ValueError, TypeError, KeyError, InvalidOperation):
                            invalid += 1
                            continue
                        if key in rows:
                            duplicates += 1
                        else:
                            rows[key] = row
    return list(rows.values()), {"invalid": invalid, "duplicates": duplicates}


def probe(day, get):
    start = instant(day + "T00:00:00Z")
    if start.date() >= datetime.now(timezone.utc).date():
        raise ValueError("completed UTC date required")
    fixtures = get("fixtures", {"sportId": 10, "statusId": 2, "hasOdds": "true",
                                "bookmakers": "22bet", "from": start.isoformat(),
                                "to": (start + timedelta(days=1)).isoformat()})
    if not isinstance(fixtures, list):
        raise ValueError("fixture response invalid")
    eligible = sorted((f for f in fixtures if valid_fixture(f)
                       and start <= instant(f["startTime"]) < start + timedelta(days=1)),
                      key=lambda f: f["fixtureId"])
    if not eligible:
        raise ValueError("no completed priced football fixture found")
    fx = eligible[0]
    payload = get("historical-odds", {"fixtureId": fx["fixtureId"], "bookmakers": ",".join(BOOKS)})
    rows, report = parse_history(fx, payload)
    return {"fixture_id": fx["fixtureId"], "eligible_fixtures": len(eligible),
            "rows": len(rows), "bookmakers": dict(Counter(r["bookmaker"] for r in rows)),
            "player_snapshots": sum(r["player_id"] != "0" for r in rows),
            "pre_match_snapshots": sum(r["pre_match"] for r in rows), **report}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--day", default=(datetime.now(timezone.utc)-timedelta(days=2)).date().isoformat())
    args = p.parse_args()
    key = op._key()
    if not key or op.requests is None:
        print("LIVE_PROBE_BLOCKED: no configured key or requests")
        return 2

    def get(path, params):
        # One attempt only per endpoint; no rotation, retries, or quota bypass.
        try:
            response = op.requests.get(BASE + "/" + path, params={**params, "apiKey": key},
                                       timeout=25, allow_redirects=False)
        except Exception:
            raise ValueError("network request failed") from None
        if response.status_code != 200:
            raise ValueError("provider HTTP " + str(response.status_code))
        try:
            return response.json()
        except Exception:
            raise ValueError("invalid JSON") from None

    try:
        report = probe(args.day, get)
        print(json.dumps(report, sort_keys=True))
        if report["bookmakers"].get("22bet", 0) == 0:
            print("LIVE_PROBE_BLOCKED: no observed 22bet historical rows")
            return 3
        print("LIVE_PROBE_VERIFIED: 22bet history; no data persisted")
        return 0
    except ValueError as exc:
        print("LIVE_PROBE_BLOCKED:", str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
