"""Exact native Pinnacle Arcadia scalar observations; shared direct and runtime guard."""
from copy import deepcopy
from datetime import datetime, timezone
import math
from netrattler_correlated_observation import (
    FIXED_LABELS, VARIABLE_LABELS, OBSERVATION, observed_related_market,
)


def _pinnacle_decimal(value):
    """Legacy converter, with finite safety; native reader requires integral American."""
    try:
        if isinstance(value, bool):
            return 0.0
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(v):
        return 0.0
    if v <= -100.0:
        return round(1.0 + 100.0 / abs(v), 4)
    if v >= 100.0:
        return round(1.0 + v / 100.0, 4)
    if 1.001 <= v <= 100.0:
        return round(v, 4)
    return 0.0


def _label(value):
    return " ".join(str(value or "").strip().lower().replace(",", ".").split()).rstrip("?")


def fetch_native_pinnacle_odds(match_id, *, requests, base, headers, cache, cache_get, cache_set):
    """Read only scalar markets bound to the requested native Pinnacle matchup."""
    if type(match_id) is not int or match_id <= 0:
        return None
    cache_key = f"native_odds_v1_{match_id}"
    cached = cache_get(cache, cache_key)
    if cached is not None:
        base_fields = {"home_win", "draw", "away_win", "over_25", "under_25", "over_15_ht", "over_05_ht"}
        fields = base_fields | {"btts_yes", "btts_yes_ht", "btts_over25_yes"}
        if (not isinstance(cached, dict) or type(cached.get("match_id")) is not int
                or cached["match_id"] != match_id or not (base_fields & set(cached))
                or set(cached) - fields - {"match_id", OBSERVATION}):
            return None
        for key in fields & set(cached):
            pv = cached[key]
            try:
                if type(pv) not in (int, float) or not math.isfinite(pv) or pv <= 1:
                    return None
            except (OverflowError, TypeError, ValueError):
                return None
        if OBSERVATION in cached:
            proof = cached[OBSERVATION]
            if (not isinstance(proof, dict) or type(proof.get("native_parent_matchup_id")) is not int
                    or proof["native_parent_matchup_id"] != match_id
                    or proof.get("decimal_price") != cached.get("btts_over25_yes")
                    or proof.get("status") != "observed_source_evidence_only_not_public_quote_receipt"):
                return None
        return deepcopy(cached)

    # A related-straight response may include foreign matchups (e.g. corners).
    # Do not accept incomplete identity, closed/alternate markets, or let later
    # contradictory duplicate rows overwrite a valid price for the same key.
    observations = {}
    conflicts = set()
    correlated_observations = []

    def native_market(market, native_id):
        if not isinstance(market, dict):
            return False
        if type(market.get("matchupId")) is not int or market["matchupId"] != native_id:
            return False
        if type(market.get("period")) is not int:
            return False
        return open_primary(market)

    def open_primary(row):
        if not isinstance(row, dict):
            return False
        if "status" in row and (not isinstance(row["status"], str) or row["status"].lower() != "open"):
            return False
        # Absent optional flags do not attest a main line; explicit flags must
        # agree with the existing main-market interpretation.
        return "isAlternate" not in row or row["isAlternate"] is False

    def record(key, price):
        if not open_primary(price):
            return
        pv = price.get("price")
        if (type(pv) not in (int, float) or not math.isfinite(pv)
                or abs(pv) < 100 or pv != int(pv)):
            return None
        decimal = _pinnacle_decimal(pv)
        if not math.isfinite(decimal) or decimal <= 1:
            return None
        if key in conflicts:
            return
        if key in observations and observations[key] != pv:
            observations.pop(key)
            conflicts.add(key)
        else:
            observations[key] = pv
            return decimal
        return None

    try:
        r = requests.get(
            f"{base}/matchups/{match_id}/markets/related/straight",
            headers=headers,
            timeout=10,
        )
        if not r.ok:
            cache_set(cache, cache_key, None)
            return None

        markets = r.json()
        if not isinstance(markets, list):
            cache_set(cache, cache_key, None)
            return None
        for market in markets:
            if not native_market(market, match_id):
                continue
            mtype = market.get("type")
            period = market["period"]
            prices = market.get("prices")
            if not isinstance(prices, list):
                continue
            for price in prices:
                if not isinstance(price, dict):
                    continue
                des, pts = price.get("designation"), price.get("points")
                key = None
                if mtype == "moneyline" and period == 0:
                    key = {"home": "home_win", "draw": "draw", "away": "away_win"}.get(des) if isinstance(des, str) else None
                elif mtype == "total" and type(pts) in (int, float):
                    if period == 0 and pts == 2.5:
                        key = {"over": "over_25", "under": "under_25"}.get(des) if isinstance(des, str) else None
                    elif period == 1 and des == "over":
                        key = {1.5: "over_15_ht", 0.5: "over_05_ht"}.get(pts)
                if key:
                    record(key, price)
        if not observations:
            cache_set(cache, cache_key, None)
            return None

        # BTTS / BTTS+Over2.5: retain only children demonstrably belonging to
        # this native parent, and only exact native child market observations.
        try:
            r2 = requests.get(
                f"{base}/matchups/{match_id}/related",
                headers=headers, timeout=8,
            )
            if r2.ok:
                children = r2.json()
                if isinstance(children, list):
                    counts = {}
                    for sub in children:
                        if isinstance(sub, dict) and type(sub.get("id")) is int:
                            counts[sub["id"]] = counts.get(sub["id"], 0) + 1
                    for sub in children:
                        if not isinstance(sub, dict):
                            continue
                        sub_id = sub.get("id")
                        if type(sub_id) is not int or sub_id <= 0 or sub_id == match_id or counts[sub_id] != 1:
                            continue
                        parent_ids = [sub[k] for k in ("parentId", "parentMatchupId") if k in sub]
                        if "parent" in sub:
                            parent = sub["parent"]
                            parent_ids.append(parent.get("id") if isinstance(parent, dict) else None)
                        if not parent_ids or any(type(pid) is not int or pid != match_id for pid in parent_ids):
                            continue
                        special = sub.get("special")
                        special = special if isinstance(special, dict) else {}
                        sub_desc, special_desc = _label(sub.get("description")), _label(special.get("description"))
                        if sub_desc and special_desc and sub_desc != special_desc:
                            continue
                        desc = special_desc or sub_desc
                        explicit_ht = desc in {"both teams to score 1st half", "both teams to score first half",
                                               "both teams to score - 1st half"}
                        if desc in {"both teams to score", "btts"} or explicit_ht:
                            kind = "plain"
                            allowed_names = {"yes"}
                        elif desc in FIXED_LABELS:
                            kind = "combo"
                            allowed_names = {"yes", "yes & over 2.5", "yes and over 2.5"}
                        elif desc in VARIABLE_LABELS:
                            kind = "combo_total"
                            allowed_names = {"yes & over 2.5", "yes and over 2.5"}
                        else:
                            continue
                        participants = sub.get("participants")
                        if not isinstance(participants, list):
                            continue
                        participant_ids = {}
                        invalid_participant = False
                        for participant in participants:
                            if not isinstance(participant, dict) or type(participant.get("id")) is not int or participant["id"] <= 0:
                                invalid_participant = True
                                break
                            pid = participant["id"]
                            name = _label(participant.get("name"))
                            if pid in participant_ids or not name:
                                invalid_participant = True
                                break
                            participant_ids[pid] = name
                        if invalid_participant:
                            continue
                        yes_ids = [pid for pid, name in participant_ids.items() if name in allowed_names]
                        if len(yes_ids) != 1:
                            continue
                        yes_id = yes_ids[0]
                        rs = requests.get(
                            f"{base}/matchups/{sub_id}/markets/straight",
                            headers=headers, timeout=8,
                        )
                        if not rs.ok:
                            if kind != "plain":
                                correlated_observations.append(None)
                            continue
                        child_markets = rs.json()
                        if not isinstance(child_markets, list):
                            if kind != "plain":
                                correlated_observations.append(None)
                            continue
                        received_at = datetime.now(timezone.utc).isoformat()
                        for m in child_markets:
                            # Only categorical moneyline shape, not totals/spreads
                            # on the same native child ID. The explicit native Yes
                            # participant must match; home is not inferred to mean Yes.
                            if not native_market(m, sub_id) or m.get("type") != "moneyline":
                                continue
                            prices = m.get("prices")
                            if not isinstance(prices, list):
                                continue
                            for price in prices:
                                if not isinstance(price, dict):
                                    continue
                                if type(price.get("participantId")) is not int or price["participantId"] != yes_id:
                                    continue
                                designation = _label(price.get("designation"))
                                if designation and designation not in {participant_ids[yes_id], "yes", "home"}:
                                    continue
                                # Reject any unrelated numeric line at either level.
                                lines = [scope[k] for scope in (m, price) for k in ("points", "line")
                                         if k in scope and scope[k] is not None]
                                if lines and (kind == "plain" or any(
                                        type(line) not in (int, float) or line != 2.5 for line in lines)):
                                    continue
                                pp = m["period"]
                                if kind in {"combo", "combo_total"} and pp == 0:
                                    decimal = record("btts_over25_yes", price)
                                    proof = observed_related_market(match_id, sub, m, price, decimal, received_at) if decimal is not None else None
                                    correlated_observations.append(proof)
                                elif kind == "plain" and pp == 0 and not explicit_ht:
                                    record("btts_yes", price)
                                elif kind == "plain" and pp == 1:
                                    record("btts_yes_ht", price)
        except Exception:
            correlated_observations.append(None)

        result = {"match_id": match_id, **{key: _pinnacle_decimal(pv) for key, pv in observations.items()}}
        if (result.get("btts_over25_yes") is not None and len(correlated_observations) == 1
                and correlated_observations[0] is not None):
            result[OBSERVATION] = correlated_observations[0]
        cache_set(cache, cache_key, deepcopy(result))
        return result
    except Exception:
        cache_set(cache, cache_key, None)
        return None

