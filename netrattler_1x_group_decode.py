"""Prove which stat each unnamed 1xBet player-prop group (G) is, from results.
For each G and candidate stat: Brier score of implied prob 1/odds vs the real
outcome (stat > line) from player_game_log. Read-only; writes ranking to diag."""
import os, re, json, unicodedata, datetime, math, requests

STATS = ["shots", "sot", "goals", "assists", "fouls_committed", "fouls_won", "tackles",
         "yellow_cards", "saves", "offsides", "passes"]

def norm(n):
    v = unicodedata.normalize("NFKD", str(n or "").lower())
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in v if not unicodedata.combining(c)))

def fetch(url, key, table, params):
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    out, start = [], 0
    while True:
        r = requests.get(f"{url.rstrip('/')}/rest/v1/{table}", params=params,
                         headers=dict(h, **{"Range-Unit": "items", "Range": f"{start}-{start+999}"}), timeout=60)
        r.raise_for_status()
        b = r.json(); out += b
        if len(b) < 1000 or start > 200000: break
        start += 1000
    return out

def rank_groups(agg, min_n=15):
    """agg[g][stat] = [n, sum_brier, sum_y]. Raw Brier favours rare stats (goals/assists are almost always 0),
    so rank by skill vs the constant base-rate forecast; skip degenerate stats (base rate <3% or >97%)."""
    res = {}
    for g, d in agg.items():
        rk = []
        for st, (n, b, sy) in d.items():
            if n < min_n:
                continue
            ybar = sy / n
            if not 0.03 <= ybar <= 0.97:
                continue
            base = ybar * (1 - ybar)
            rk.append((round(1 - (b / n) / base, 4), st, n, round(ybar, 3)))
        rk.sort(reverse=True)
        res[g] = rk[:3]
    return res


def clear_winner(rk, min_n=40, min_gap=0.05, min_skill=0.05):
    """First entry must have n>=min_n, positive skill and lead the runner-up by min_gap."""
    if not rk or rk[0][2] < min_n or rk[0][0] < min_skill:
        return None
    if len(rk) > 1 and rk[0][0] - rk[1][0] < min_gap:
        return None
    return rk[0][1]


def load_player_logs(vu, vk, mu, mk, params):
    """Use the archive first; recover from a missing V2 REST endpoint using MAIN."""
    try:
        return fetch(vu, vk, "player_game_log", params)
    except requests.HTTPError as exc:
        if getattr(exc.response, "status_code", None) != 404:
            raise
        print("V2 player_game_log returned HTTP 404; reading MAIN player_game_log instead")
        return fetch(mu, mk, "player_game_log", params)

NOLINE_GROUPS = ("117", "118", "1156", "1158", "3091", "3093", "3241", "3243")
HYPS = {"goals>=1 (anytime)": lambda r: (r.get("goals") or 0) >= 1, "goals>=2": lambda r: (r.get("goals") or 0) >= 2,
        "goals>=3": lambda r: (r.get("goals") or 0) >= 3, "assists>=1": lambda r: (r.get("assists") or 0) >= 1,
        "goals+assists>=1": lambda r: (r.get("goals") or 0) + (r.get("assists") or 0) >= 1,
        "sot>=1": lambda r: (r.get("sot") or 0) >= 1, "shots>=1": lambda r: (r.get("shots") or 0) >= 1}


def decode_noline(snaps, idx):
    """Gruppen ohne Linie (Torschuetze u. a.): Brier-Skill der Quote 1/odds gegen Hypothesen mit seltenen Ereignissen."""
    agg = {}
    for s in snaps:
        cands = idx.get(norm(s["player"]))
        if not cands:
            continue
        cap = s["captured_at"][:10]
        mn = norm(s["match_name"])
        row = next((c for c in cands if norm(c["home_team"]) in mn and norm(c["away_team"]) in mn and cap <= c["match_date"] <= (datetime.date.fromisoformat(cap) + datetime.timedelta(days=4)).isoformat()), None)
        if not row:
            continue
        try:
            p = 1 / float(s["odds"])
        except Exception:
            continue
        for name, fn in HYPS.items():
            y = 1.0 if fn(row) else 0.0
            a = agg.setdefault(str(s["g"]), {}).setdefault(name, [0, 0.0, 0.0])
            a[0] += 1; a[1] += (y - p) ** 2; a[2] += y
    out = {}
    for g, d in agg.items():
        rk = []
        for st, (n, b, sy) in d.items():
            ybar = sy / n if n else 0
            if n < 30 or ybar <= 0 or ybar >= 1:
                continue
            # Quote enthaelt Marge: Kalibrierung ueber Hit-Rate vs. mittlere implizite Wahrscheinlichkeit
            rk.append({"hyp": st, "n": n, "hit": round(ybar, 3), "brier": round(b / n, 4), "skill": round(1 - (b / n) / (ybar * (1 - ybar)), 3)})
        rk.sort(key=lambda x: -x["skill"])
        out[g] = rk[:3]
    return out


def eligible_snapshot(snapshot, *, noline=False):
    """Only snapshots capable of a valid probability/outcome comparison."""
    if not isinstance(snapshot, dict) or not all(isinstance(snapshot.get(k),str) and norm(snapshot[k]) for k in ("player","match_name")):
        return False
    if type(snapshot.get("g")) not in (str,int) or not norm(snapshot["g"]):
        return False
    try:
        cap = datetime.date.fromisoformat(snapshot["captured_at"][:10])
        if cap + datetime.timedelta(days=4) < datetime.date(2026,10,10):
            return False
        if isinstance(snapshot.get("odds"), bool):
            return False
        odds = float(snapshot["odds"])
        if not math.isfinite(odds) or odds <= 1:
            return False
        if noline:
            return snapshot.get("line") is None and str(snapshot["g"]) in NOLINE_GROUPS
        if isinstance(snapshot.get("line"), bool):
            return False
        line = float(snapshot["line"])
        return math.isfinite(line) and line >= 0
    except (ValueError,TypeError,KeyError,OverflowError):
        return False


def history_params(snaps):
    dates = [datetime.date.fromisoformat(s["captured_at"][:10]) for s in snaps]
    lower = max(datetime.date(2026,10,10),min(dates))
    upper = max(dates) + datetime.timedelta(days=4)
    return {"select":"player_name,home_team,away_team,match_date,"+",".join(STATS),
            "and":f"(match_date.gte.{lower.isoformat()},match_date.lte.{upper.isoformat()})"}


def main():
    mu, mk = os.environ["MAIN_URL"], os.environ["MAIN_KEY"]
    snaps = fetch(mu, mk, "x1_player_snapshots", {"select": "captured_at,match_name,g,t,line,odds,player,side", "line": "not.is.null"})
    snaps_nl = []
    for g in NOLINE_GROUPS:
        snaps_nl += fetch(mu, mk, "x1_player_snapshots", {"select": "captured_at,match_name,g,t,line,odds,player,side", "g": f"eq.{g}", "line": "is.null"})
    raw_snaps, raw_noline = len(snaps),len(snaps_nl)
    snaps = [s for s in snaps if eligible_snapshot(s)]
    snaps_nl = [s for s in snaps_nl if eligible_snapshot(s, noline=True)]
    eligible = snaps + snaps_nl
    # Without a usable snapshot there is no possible history match.
    logs = (load_player_logs(os.environ["V2_URL"], os.environ["V2_KEY"], mu, mk, history_params(eligible))
            if eligible else [])
    idx = {}
    for l in logs:
        idx.setdefault(norm(l["player_name"]), []).append(l)
    agg = {}
    matched = 0
    for s in snaps:
        cands = idx.get(norm(s["player"]))
        if not cands: continue
        cap = s["captured_at"][:10]
        mn = norm(s["match_name"])
        row = next((c for c in cands if norm(c["home_team"]) in mn and norm(c["away_team"]) in mn and cap <= c["match_date"] <= (datetime.date.fromisoformat(cap) + datetime.timedelta(days=4)).isoformat()), None)
        if not row: continue
        matched += 1
        try: line, p = float(s["line"]), 1 / float(s["odds"])
        except Exception: continue
        for st in STATS:
            v = row.get(st)
            if v is None: continue
            y = 1.0 if float(v) > line else 0.0
            a = agg.setdefault(str(s["g"]), {}).setdefault(st, [0, 0.0, 0.0])
            a[0] += 1; a[1] += (y - p) ** 2; a[2] += y
    nl = decode_noline(snaps_nl, idx)
    try:
        requests.post(f"{mu.rstrip('/')}/rest/v1/netrattler_card_diag", headers={"apikey": mk, "Authorization": f"Bearer {mk}", "Content-Type": "application/json"},
                      json={"info": {"probe": "1x_group_decode_noline", "snaps": len(snaps_nl), "raw_snaps": raw_noline, "history_skipped": not eligible, "ranking": nl}}, timeout=30)
    except Exception:
        pass
    res = rank_groups(agg)
    espn = [l for l in logs if l.get("fouls_committed") is not None]
    out = {"probe": "1x_group_decode", "rows_with_fouls": len(espn), "rows_total": len(logs), "snaps": len(snaps), "raw_snaps": raw_snaps, "eligible_noline": len(snaps_nl), "history_skipped": not eligible, "logs": len(logs), "matched": matched, "ranking": res, "winners": {g: clear_winner(rk) for g, rk in res.items() if clear_winner(rk)}}
    print(json.dumps(out)[:4000])
    r = requests.post(f"{mu.rstrip('/')}/rest/v1/netrattler_card_diag",
                      headers={"apikey": mk, "Authorization": f"Bearer {mk}", "Content-Type": "application/json"},
                      json={"info": out}, timeout=30)
    print("diag", r.status_code)

if __name__ == "__main__":
    main()
