"""Diagnostic hypotheses for unnamed 1xBet player-prop groups, not verified market mappings.
Compare observed game stats with an explicitly unverified over/threshold assumption.
No native bookmaker event/player or side crosswalk exists; writes diagnostics only."""
import os, re, json, unicodedata, datetime, math, requests

STATS = ["shots", "sot", "goals", "assists", "fouls_committed", "fouls_won", "tackles",
         "yellow_cards", "saves", "offsides", "passes"]

def norm(n):
    v = unicodedata.normalize("NFKD", str(n or "").lower())
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in v if not unicodedata.combining(c)))

def fetch(url, key, table, params):
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    out, start = [], 0
    seen = set()
    pk = ('id',) if table == 'x1_player_snapshots' else ('player_key','event_id') if table == 'player_game_log' else ()
    while True:
        r = requests.get(f"{url.rstrip('/')}/rest/v1/{table}", params=params,
                         headers=dict(h, **{"Range-Unit": "items", "Range": f"{start}-{start+999}"}), timeout=60)
        r.raise_for_status()
        b = r.json()
        if not isinstance(b,list) or len(b)>1000 or not all(isinstance(row,dict) for row in b):
            raise ValueError(f"{table} invalid page")
        if pk:
            for row in b:
                values = tuple(row.get(k) for k in pk)
                if any(type(v) not in (str,int) or not str(v).strip() for v in values):
                    raise ValueError(f"{table} invalid page identity")
                identity = tuple(str(v) for v in values)
                if identity in seen:
                    raise ValueError(f"{table} duplicate page identity")
                seen.add(identity)
        out += b
        if len(b) < 1000: break
        if start >= 200000:
            raise RuntimeError(f"{table} page cap reached; incomplete evidence")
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
def observed(value):
    """Finite nonnegative observed numeric value; NULL is not zero."""
    if type(value) not in (str,int,float):
        return None
    try:
        v = float(value)
        return v if math.isfinite(v) and v >= 0 else None
    except (ValueError,TypeError,OverflowError):
        return None


def threshold(row, stat, minimum=1):
    v = observed(row.get(stat))
    return None if v is None else v >= minimum


def goals_assists(row):
    goals = observed(row.get("goals"))
    assists = observed(row.get("assists"))
    return None if goals is None or assists is None else goals + assists >= 1


HYPS = {"goals>=1 (anytime)": lambda r: threshold(r,"goals"),
        "goals>=2": lambda r: threshold(r,"goals",2),
        "goals>=3": lambda r: threshold(r,"goals",3),
        "assists>=1": lambda r: threshold(r,"assists"),
        "goals+assists>=1": goals_assists,
        "sot>=1": lambda r: threshold(r,"sot"),
        "shots>=1": lambda r: threshold(r,"shots")}


def words(value):
    if not isinstance(value,str):
        return ""
    v = unicodedata.normalize("NFKD",value.lower())
    return re.sub(r"[^a-z0-9]+"," ","".join(c for c in v if not unicodedata.combining(c))).strip()


def contains_team(match, label):
    return bool(label and f" {label} " in f" {match} ")


def native_identifier(value):
    return (type(value) is int and value > 0) or (type(value) is str and bool(value.strip()) and value != "0")


def match_candidate(snapshot, idx):
    # No bookmaker event/player IDs exist in the snapshot schema. A unique
    # name/team/date overlap is only a hypothesis, never an identity proof.
    cands = idx.get(norm(snapshot["player"]), [])
    cap = snapshot["captured_at"][:10]
    end = (datetime.date.fromisoformat(cap)+datetime.timedelta(days=4)).isoformat()
    mn = words(snapshot["match_name"])
    matches = []
    for row in cands:
        home,away = words(row.get("home_team")),words(row.get("away_team"))
        day = row.get("match_date")
        if (not home or not away or home == away or contains_team(home,away) or contains_team(away,home)
                or not contains_team(mn,home) or not contains_team(mn,away)
                or not isinstance(day,str) or not cap <= day <= end):
            continue
        try:
            if datetime.date.fromisoformat(day).isoformat() != day:
                continue
        except ValueError:
            continue
        matches.append(row)
    if len(matches) != 1:
        return None
    row = matches[0]
    mins = observed(row.get("minutes"))
    if (mins is None or mins <= 0 or not native_identifier(row.get("event_id"))
            or not native_identifier(row.get("player_id")) or not str(row.get("source") or "").strip()):
        return None
    return row


def hypothesis_key(snapshot):
    # Side code is source-native, but its over/under meaning is unverified.
    # Never aggregate different unknown side codes as if they were one market.
    return f"{snapshot['g']}:side={snapshot['side']}"


def decode_noline(snaps, idx):
    """Gruppen ohne Linie (Torschuetze u. a.): Brier-Skill der Quote 1/odds gegen Hypothesen mit seltenen Ereignissen."""
    agg = {}
    for s in snaps:
        row = match_candidate(s,idx)
        if not row:
            continue
        try:
            p = 1 / float(s["odds"])
        except Exception:
            continue
        for name, fn in HYPS.items():
            outcome = fn(row)
            if outcome is None:
                continue
            y = 1.0 if outcome else 0.0
            a = agg.setdefault(hypothesis_key(s), {}).setdefault(name, [0, 0.0, 0.0])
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
    if type(snapshot.get("side")) is not int:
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
    return {"select":"player_key,event_id,player_id,source,minutes,player_name,home_team,away_team,match_date,"+",".join(STATS), "order":"player_key.asc,event_id.asc",
            "and":f"(match_date.gte.{lower.isoformat()},match_date.lte.{upper.isoformat()})"}


def main():
    mu, mk = os.environ["MAIN_URL"], os.environ["MAIN_KEY"]
    snaps = fetch(mu, mk, "x1_player_snapshots", {"select": "id,captured_at,match_name,g,t,line,odds,player,side", "order": "id.asc", "line": "not.is.null"})
    snaps_nl = []
    for g in NOLINE_GROUPS:
        snaps_nl += fetch(mu, mk, "x1_player_snapshots", {"select": "id,captured_at,match_name,g,t,line,odds,player,side", "order": "id.asc", "g": f"eq.{g}", "line": "is.null"})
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
        row = match_candidate(s,idx)
        if not row or not any(observed(row.get(st)) is not None for st in STATS): continue
        matched += 1
        try: line, p = float(s["line"]), 1 / float(s["odds"])
        except Exception: continue
        for st in STATS:
            v = observed(row.get(st))
            if v is None: continue
            y = 1.0 if v > line else 0.0
            a = agg.setdefault(hypothesis_key(s), {}).setdefault(st, [0, 0.0, 0.0])
            a[0] += 1; a[1] += (y - p) ** 2; a[2] += y
    nl = decode_noline(snaps_nl, idx)
    try:
        requests.post(f"{mu.rstrip('/')}/rest/v1/netrattler_card_diag", headers={"apikey": mk, "Authorization": f"Bearer {mk}", "Content-Type": "application/json"},
                      json={"info": {"probe": "1x_group_decode_noline", "snaps": len(snaps_nl), "raw_snaps": raw_noline, "history_skipped": not eligible, "hypothesis_only": True, "side_semantics_verified": False, "native_crosswalk_verified": False, "ranking": nl}}, timeout=30)
    except Exception:
        pass
    res = rank_groups(agg)
    espn = [l for l in logs if observed(l.get("fouls_committed")) is not None]
    out = {"probe": "1x_group_decode", "rows_with_fouls": len(espn), "rows_total": len(logs), "snaps": len(snaps), "raw_snaps": raw_snaps, "eligible_noline": len(snaps_nl), "history_skipped": not eligible, "logs": len(logs), "matched": matched, "ranking": res, "hypothesis_only": True, "side_semantics_verified": False, "native_crosswalk_verified": False, "line_direction_assumption": "over_unverified", "winners": {}, "hypothesis_candidates": {g: clear_winner(rk) for g, rk in res.items() if clear_winner(rk)}}
    print(json.dumps(out)[:4000])
    r = requests.post(f"{mu.rstrip('/')}/rest/v1/netrattler_card_diag",
                      headers={"apikey": mk, "Authorization": f"Bearer {mk}", "Content-Type": "application/json"},
                      json={"info": out}, timeout=30)
    print("diag", r.status_code)

if __name__ == "__main__":
    main()
