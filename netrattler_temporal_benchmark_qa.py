"""Strict offline NETRATTLER model/CLV evaluation. No network or DB access."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import isfinite
import json
import sys


def stamp(value):
    if not isinstance(value, str):
        raise ValueError("unverified timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("unverified timestamp")
    return parsed.astimezone(timezone.utc)


def number(value, lower, upper):
    if isinstance(value, bool):
        raise ValueError("bad number")
    v = float(value)
    if not isfinite(v) or not lower <= v <= upper:
        raise ValueError("bad number")
    return v


def identity(q):
    if q.get("quote_verified") is not True:
        raise ValueError("unverified quote")
    keys = ("provider", "fixture_id", "bookmaker", "market", "selection")
    fields = tuple(q.get(k) for k in keys)
    if any(not isinstance(v, str) or not v.strip() for v in fields):
        raise ValueError("missing exact quote identity")
    provider, fixture, book, market, selection = (v.strip() for v in fields)
    line = q.get("line")
    if market == "totals_2_5" and (Decimal(str(line)) != Decimal("2.5") or selection not in {"over_2_5", "under_2_5"}):
        raise ValueError("wrong totals line or selection")
    elif market == "btts" and (line is not None or selection not in {"yes", "no"}):
        raise ValueError("wrong BTTS line or selection")
    elif market == "1x2" and (line is not None or selection not in {"home", "draw", "away"}):
        raise ValueError("wrong 1X2 line or selection")
    elif market not in {"totals_2_5", "btts", "1x2"}:
        raise ValueError("unsupported market")
    return provider, fixture, book, market, selection


def closes(opening, quotes, decision, kickoff, max_age=timedelta(minutes=30)):
    origin = identity(opening)
    if not stamp(opening.get("observed_at")) <= decision < kickoff:
        raise ValueError("opening not observed by decision")
    if stamp(opening.get("kickoff_at")) != kickoff:
        raise ValueError("conflicting kickoff")
    opened = number(opening.get("odds"), 1.01, 50)
    candidates = {}
    for q in quotes:
        try:
            if identity(q) != origin or stamp(q.get("kickoff_at")) != kickoff:
                continue
            observed = stamp(q.get("observed_at"))
            if not (decision < observed < kickoff and kickoff - observed <= max_age):
                continue
            candidates.setdefault(observed, set()).add(number(q.get("odds"), 1.01, 50))
        except (ValueError, TypeError, ArithmeticError, AttributeError):
            continue
    if not candidates or len(candidates[max(candidates)]) != 1:
        raise ValueError("no unambiguous exact pre-match close")
    return opened, next(iter(candidates[max(candidates)]))


def evaluate(cases, quotes):
    """Report only identical held-out candidates with two pre-match model predictions."""
    rejections = Counter()
    measured = []
    event_keys = Counter()
    for c in cases:
        try:
            provider, fixture, _book, market, selection = identity(c["opening"])
            event_keys[(provider, fixture, market, selection)] += 1
        except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
            continue
    index = {}
    for q in quotes:
        try:
            index.setdefault(identity(q), []).append(q)
        except (ValueError, TypeError, ArithmeticError, AttributeError):
            continue
    for case in cases:
        try:
            decision, kickoff = stamp(case["decision_at"]), stamp(case["kickoff_at"])
            prediction_time = stamp(case["prediction_recorded_at"])
            if not (max(stamp(case["candidate_training_through"]), stamp(case["baseline_training_through"]))
                    < prediction_time <= decision < kickoff):
                raise ValueError("not a temporal held-out prediction")
            if case.get("settlement_verified") is not True or case.get("outcome") not in {"win", "loss"}:
                raise ValueError("no verified win or loss")
            if stamp(case["settled_at"]) < kickoff:
                raise ValueError("settlement predates kickoff")
            opening = case["opening"]
            provider, fixture, book, market, selection = identity(opening)
            if (case.get("result_fixture_provider"), case.get("result_fixture_id")) != (provider, fixture):
                raise ValueError("no same-namespace result receipt")
            if (case.get("result_market"), case.get("result_selection"), case.get("result_line")) != (market, selection, opening.get("line")):
                raise ValueError("result receipt has another market or line")
            key = provider, fixture, market, selection
            if event_keys[key] != 1:
                raise ValueError("repeated fixture-market-selection")
            candidate = number(case["candidate_probability"], 0, 1)
            baseline = number(case["baseline_probability"], 0, 1)
            opened, close = closes(opening, index.get((provider, fixture, book, market, selection), ()), decision, kickoff)
        except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError) as exc:
            reasons = {"no unambiguous exact pre-match close", "not a temporal held-out prediction",
                       "no same-namespace result receipt", "repeated fixture-market-selection",
                       "no verified win or loss", "opening not observed by decision", "conflicting kickoff",
                       "settlement predates kickoff", "missing exact quote identity", "unverified quote",
                       "unverified timestamp", "unsupported market"}
            reason = str(exc)
            rejections[reason if reason in reasons else "invalid or missing evidence"] += 1
            continue
        y = int(case["outcome"] == "win")
        measured.append(((candidate-y)**2, (baseline-y)**2, opened/close-1))

    n = len(measured)
    avgs = [round(sum(r[i] for r in measured)/n, 6) for i in range(3)] if n else [None]*3
    return {"paired": n, "rejected": dict(rejections), "candidate_brier": avgs[0],
            "baseline_brier": avgs[1], "mean_same_book_clv": avgs[2],
            "candidate_minus_baseline_brier": round(avgs[0]-avgs[1], 6) if n else None}


if __name__ == "__main__":
    data = json.load(sys.stdin)
    print(json.dumps(evaluate(data["cases"], data["quotes"]), indent=2, sort_keys=True))
