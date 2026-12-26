"""footballdata.io collector (free plan: 1000 req/month). Max 25 requests/run, 1 run/day.
Stores finished-match team stats (fouls, cards, corners, shots, xG, HT goals) in fdio_match_stats."""
import os
import re
import requests
from netrattler_quota_retry import without_retries

BASE = "https://footballdata.io/api/v1"
KEY = os.getenv("FOOTBALLDATA_IO_KEY", "").strip()
SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
MAX_REQ = int(os.getenv("FDIO_MAX_REQ", "25"))
STAT_KEYS = ("fouls", "yellow_cards", "red_cards", "cards", "corners", "shots", "shots_on_target",
             "offsides", "possession", "xg", "half_time_goals", "penalties_won")


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def parse_match(data):
    """data = response['data'] of /matches/{id}/stats -> row dict or None."""
    m = (data or {}).get("match") or {}
    st = (data or {}).get("stats") or {}
    if m.get("status") != "complete" or not m.get("match_id"):
        return None
    sc = m.get("score") or {}
    ht = st.get("half_time_goals") or {}
    return {
        "match_id": str(m["match_id"]),
        "match_date": (m.get("match_date") or "").replace(" ", "T") + "+00:00" if m.get("match_date") else None,
        "league": (m.get("league") or {}).get("name"),
        "home_team": (m.get("home_team") or {}).get("team_name"),
        "away_team": (m.get("away_team") or {}).get("team_name"),
        "home_goals": _i(sc.get("home")), "away_goals": _i(sc.get("away")),
        "ht_home": _i(ht.get("home")), "ht_away": _i(ht.get("away")),
        "stats": {k: st[k] for k in STAT_KEYS if k in st},
    }


def _hdr():
    return {"Authorization": f"Bearer {KEY}", "Accept": "application/json"}


def _sb(h=None):
    return {"apikey": SK, "Authorization": f"Bearer {SK}", "Content-Type": "application/json", **(h or {})}


def pick_new(results, known, limit):
    ids = []
    for m in results:
        mid = str(m.get("match_id") or "")
        if mid and m.get("status") == "complete" and mid not in known and mid not in ids:
            ids.append(mid)
    return ids[:limit]


def _request(stage, method, url, **kwargs):
    try:
        with without_retries():
            response = method(url, **kwargs)
    except requests.RequestException:
        raise RuntimeError(f"fdio {stage}: transport_error") from None
    if not response.ok:
        raise RuntimeError(f"fdio {stage}: http_{response.status_code}")
    return response


def _json(response, stage):
    try:
        return response.json()
    except ValueError:
        raise RuntimeError(f"fdio {stage}: invalid_json") from None


def _data(response, stage):
    body = _json(response, stage)
    if not isinstance(body, dict):
        raise RuntimeError(f"fdio {stage}: invalid_envelope")
    if body.get("success") is False or body.get("error"):
        raise RuntimeError(f"fdio {stage}: provider_error")
    if "success" in body and body["success"] is not True:
        raise RuntimeError(f"fdio {stage}: invalid_envelope")
    return body.get("data")


def _match_id(value):
    # Provider public IDs are integers; older payloads use digit strings.
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value):
        return value
    return None


def _known_ids(response, requested):
    rows = _json(response, "known_lookup")
    if not isinstance(rows, list):
        raise RuntimeError("fdio known_lookup: invalid_shape")
    # count=exact must prove a complete inventory before any detail/write.
    content_range = response.headers.get("Content-Range", "")
    if rows:
        wanted = f"0-{len(rows)-1}/{len(rows)}"
    else:
        wanted = "*/0"
    if content_range != wanted:
        raise RuntimeError("fdio known_lookup: incomplete_inventory")
    known = set()
    for row in rows:
        mid = _match_id(row.get("match_id")) if isinstance(row, dict) else None
        if mid is None or mid not in requested or mid in known:
            raise RuntimeError("fdio known_lookup: invalid_identity")
        known.add(mid)
    return known


def run():
    if not (KEY and SB and SK):
        raise RuntimeError("fdio configuration_missing")
    if MAX_REQ <= 0:
        print("saved 0; request_budget_disabled")
        return 0
    r = _request("fixture_list", requests.get, BASE + "/fixtures/results", headers=_hdr(), timeout=30)
    data = _data(r, "fixture_list")
    results = data.get("matches") if isinstance(data, dict) else data
    if not isinstance(results, list) or not all(isinstance(m, dict) for m in results):
        raise RuntimeError("fdio fixture_list: invalid_shape")
    ids = set()
    for m in results:
        mid = _match_id(m.get("match_id"))
        if mid is None:
            raise RuntimeError("fdio fixture_list: invalid_identity")
        ids.add(mid)
    if not ids:
        print("saved 0; fixture_list_empty")
        return 0
    k = _request("known_lookup", requests.get,
                 f"{SB}/rest/v1/fdio_match_stats?select=match_id&match_id=in.({','.join(sorted(ids))})",
                 headers=_sb({"Prefer": "count=exact"}), timeout=20)
    known = _known_ids(k, ids)
    saved = 0
    rejected = 0
    selected = pick_new(results, known, MAX_REQ - 1)
    if not selected:
        print("saved 0; no_new_complete_fixtures_within_budget")
        return 0
    for mid in selected:
        s = _request("match_detail", requests.get, f"{BASE}/matches/{mid}/stats",
                     headers=_hdr(), timeout=30)
        detail = _data(s, "match_detail")
        if not isinstance(detail, dict) or not isinstance(detail.get("match"), dict):
            raise RuntimeError("fdio match_detail: invalid_shape")
        if _match_id(detail["match"].get("match_id")) != mid:
            raise RuntimeError("fdio match_detail: invalid_identity")
        try:
            row = parse_match(detail)
        except (AttributeError, TypeError, ValueError):
            raise RuntimeError("fdio match_detail: invalid_shape") from None
        if not row:
            rejected += 1
            continue
        _request("write", requests.post, f"{SB}/rest/v1/fdio_match_stats", json=row, timeout=20,
                 headers=_sb({"Prefer": "resolution=ignore-duplicates,return=minimal"}))
        saved += 1
    print("saved", saved, "acknowledged writes (not independently counted inserts);",
          f"detail_not_complete={rejected}")
    if not saved:
        print("::warning::fdio zero valid writes; data availability not verified")
    return saved


if __name__ == "__main__":
    run()
