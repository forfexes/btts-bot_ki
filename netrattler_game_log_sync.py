"""fplci_player_match (ESPN + FPL-Core-Insights) -> player_game_log (Quelle der Builder-Spielerwahrscheinlichkeiten).
Eine Zeile pro Spieler und Spieltag (Schluessel player_key + 'datum:player_key'). FPL liefert Kurznamen ('Haaland'),
ESPN volle Namen ('Erling Haaland'): FPL-Zeilen werden dem ESPN-Namen zugeordnet und mit ihm zu einer Zeile verschmolzen
(FPL liefert Tackles/Minuten/xG, ESPN den Rest). Alte Zeilen werden nicht geloescht."""
import os, re, sys, unicodedata, requests
from datetime import datetime, timezone
from collections import defaultdict

SB = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SK = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
H = {"apikey": SK, "Authorization": f"Bearer {SK}"}
SELECT = ("match_id,player_id,player_name,team,league,match_date,minutes,shots,shots_on,goals,assists,"
          "fouls_committed,fouls_drawn,tackles,yellow,red,saves,xg,source")


def norm_name(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", s).split()


def key_of(name):
    return " ".join(norm_name(name))


def name_covers(short, full):
    """Kurzname (auch 'B Fernandes', Initialen) passt in den vollen Namen; gleicher Nachname Pflicht."""
    if not short or not full or short[-1] != full[-1]:
        return False
    for t in short:
        if len(t) == 1:
            if not any(f.startswith(t) for f in full[:-1]):
                return False
        elif t not in full:
            return False
    return True


_TEAM_ALIAS = {"utd": "united", "spurs": "tottenham", "wolves": "wolverhampton", "forest": "nottingham",
               "brighton": "brighton", "newcastle": "newcastle", "villa": "aston"}


def _team_tokens(x):
    toks = set()
    for t in norm_name(x):
        toks.add(_TEAM_ALIAS.get(t, t))
    return toks - {"fc", "afc", "cf", "and", "hove", "albion", "hotspur"}


def team_sim(a, b):
    ta, tb = _team_tokens(a), _team_tokens(b)
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return all(any(l.startswith(t[:3]) for l in long_) for t in short)


def season_of(day):
    y, m = int(str(day)[:4]), int(str(day)[5:7])
    return y if m >= 7 else y - 1


def to_log_row(r):
    """Einzelne Zeile (ohne Zusammenfuehrung) im Zielformat; None wenn kein Einsatz belegt."""
    name = str(r.get("player_name") or "").strip()
    if not name or not r.get("match_date") or not r.get("match_id"):
        return None
    # Reject future-dated 'finished' source rows, including legacy rows already in Supabase.
    if str(r["match_date"])[:10] > datetime.now(timezone.utc).date().isoformat():
        return None
    if r.get("source") != "espn":  # ESPN liefert nur eingesetzte Spieler, aber keine Minuten
        try:
            if float(r.get("minutes") or 0) <= 0:
                return None
        except (TypeError, ValueError):
            return None
    return {
        "player_key": key_of(name), "event_id": f"{r['match_date']}:{key_of(name)}", "source": r.get("source") or "fplci",
        "player_id": str(r.get("player_id") or ""), "player_name": name, "team": r.get("team"),
        "league": r.get("league"), "match_date": r["match_date"], "minutes": r.get("minutes"),
        "shots": r.get("shots"), "sot": r.get("shots_on"), "goals": r.get("goals"), "assists": r.get("assists"),
        "fouls_committed": r.get("fouls_committed"), "fouls_won": r.get("fouls_drawn"), "tackles": r.get("tackles"),
        "yellow_cards": r.get("yellow"), "red_cards": r.get("red"), "saves": r.get("saves"), "xg": r.get("xg"),
    }


def build_canonical(rows):
    """rows: Rohzeilen aus fplci_player_match -> Liste verschmolzener Log-Zeilen."""
    espn_by_day = defaultdict(list)
    for r in rows:
        if r.get("source") == "espn" and r.get("player_name"):
            espn_by_day[r["match_date"]].append(r)
    # FPL-Spieler-ID ist nur pro Saison gueltig -> Schluessel (Saison, ID); zusaetzlich Kurzname+Verein
    name_of, short_to = {}, defaultdict(set)
    for r in rows:
        if r.get("source") == "espn" or not r.get("player_name"):
            continue
        toks = norm_name(r["player_name"])
        if not toks:
            continue
        cands = []
        for e in espn_by_day.get(r["match_date"], []):
            et = norm_name(e["player_name"])
            if name_covers(toks, et) and team_sim(r.get("team"), e.get("team")):
                cands.append(e)
        if len(cands) == 1:
            name_of.setdefault((r.get("source"), season_of(r["match_date"]), str(r.get("player_id"))), cands[0]["player_name"])
            short_to[key_of(r["player_name"])].add((cands[0]["player_name"], cands[0].get("team")))
    merged = {}
    for r in rows:
        rr = dict(r)
        if r.get("source") != "espn":
            canon = name_of.get((r.get("source"), season_of(r["match_date"]), str(r.get("player_id"))))
            if not canon:  # Vorsaison: Kurzname eindeutig und gleicher Verein
                opts = short_to.get(key_of(r["player_name"]), set())
                names = {n for n, _ in opts}
                if len(names) == 1 and any(team_sim(r.get("team"), t) for _, t in opts):
                    canon = next(iter(names))
            if canon:
                rr["player_name"] = canon
        row = to_log_row(rr)
        if not row:
            continue
        k = (row["player_key"], row["match_date"])
        old = merged.get(k)
        if old is None:
            merged[k] = row
        else:
            # Verschmelzen: FPL-Werte fuer minutes/tackles/xg bevorzugen, sonst erste nichtleere
            fpl_first = row if row["source"] != "espn" else old
            other = old if fpl_first is row else row
            out = dict(other)
            for f, v in fpl_first.items():
                if v is not None and (f in ("minutes", "tackles", "xg") or out.get(f) is None):
                    out[f] = v
            out["source"] = "apif+history" if "apif" in (row["source"], old["source"]) else "fpl+espn"
            merged[k] = out
    return list(merged.values())


def trim_rows(rows, max_games=25, active_days=60, today=None):
    """Speicher sparen: je Spieler nur die letzten max_games Spiele, Spieler ohne Einsatz seit active_days entfallen."""
    from datetime import date, timedelta
    ref = today or date.today()
    cutoff = (ref - timedelta(days=active_days)).isoformat()
    by = defaultdict(list)
    today_s = ref.isoformat()
    for r in rows:
        if str(r.get("match_date") or "")[:10] > today_s:
            continue
        by[r["player_key"]].append(r)
    out = []
    for lst in by.values():
        lst.sort(key=lambda x: x["match_date"], reverse=True)
        if lst[0]["match_date"] < cutoff:
            continue
        out.extend(lst[:max_games])
    return out


class QuotaPaused(RuntimeError):
    pass


def fetch_all():
    """Liest nur das aktive Fenster (Egress-Schutz: frueher komplette 347k-Zeilen-Tabelle 2x/Tag)."""
    from datetime import timedelta
    days = int(os.getenv("GAME_LOG_FETCH_DAYS", "540"))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    rows, off = [], 0
    while True:
        r = requests.get(f"{SB}/rest/v1/fplci_player_match", headers=H, timeout=60, params={
            "select": SELECT, "order": "match_id.asc,player_id.asc", "limit": "1000", "offset": str(off),
            "match_date": f"gte.{since}"})
        if r.status_code == 402:
            raise QuotaPaused("Supabase-Quota (402)")
        if not r.ok:
            raise RuntimeError(f"lesen fehlgeschlagen {r.status_code}")
        part = r.json()
        if not part:
            return rows
        rows.extend(part)
        off += 1000


KEY_FIELDS = ("player_key", "event_id")
# Only fields emitted by to_log_row() may be compared or upserted.
LOG_FIELDS = KEY_FIELDS + (
    "source", "player_id", "player_name", "team", "league", "match_date",
    "minutes", "shots", "sot", "goals", "assists", "fouls_committed",
    "fouls_won", "tackles", "yellow_cards", "red_cards", "saves", "xg",
)


def _key(row):
    key = tuple(row[f] for f in KEY_FIELDS)
    if not all(isinstance(value, str) and value.strip() for value in key):
        raise ValueError("invalid comparison key")
    return key


def _read_existing(fields, **filters):
    """Require a complete, consistent PostgREST range and reject duplicate keys."""
    out, offset, total = {}, 0, None
    while True:
        r = requests.get(f"{SB}/rest/v1/player_game_log", timeout=60,
                         headers={**H, **({"Prefer": "count=exact"} if offset == 0 else {})},
                         params={"select": ",".join(fields), "order": "player_key.asc,event_id.asc",
                                 "limit": "1000", "offset": str(offset), **filters})
        if r.status_code == 402:
            raise QuotaPaused("Supabase-Quota (402)")
        if not r.ok:
            raise ValueError("comparison HTTP read failed")
        part = r.json()
        if not isinstance(part, list) or len(part) > 1000:
            raise ValueError("invalid comparison page")
        interval, _, count = r.headers.get("Content-Range", "").partition("/")
        if offset == 0:
            if not count.isdecimal():
                raise ValueError("missing exact comparison count")
            total = int(count)
        elif count != "*" and (not count.isdecimal() or int(count) != total):
            raise ValueError("comparison count changed")
        if part:
            if interval != f"{offset}-{offset + len(part) - 1}" or offset + len(part) > total:
                raise ValueError("unexpected comparison range")
            for row in part:
                if not isinstance(row, dict) or not set(fields).issubset(row):
                    raise ValueError("incomplete comparison row")
                key = _key(row)
                if key in out:
                    raise ValueError("repeated comparison key")
                out[key] = row
        elif total != 0 or interval != "*":
            raise ValueError("comparison ended early")
        offset += len(part)
        if offset == total:
            return out


def fetch_existing_keys():
    return _read_existing(KEY_FIELDS + ("match_date",))


def _cutoff(today=None, refresh_days=None):
    from datetime import date as _date, timedelta
    refresh_days = int(os.getenv("GAME_LOG_REFRESH_DAYS", "7")) if refresh_days is None else refresh_days
    today = today or datetime.now(timezone.utc).date()
    if isinstance(today, str):
        today = _date.fromisoformat(today)
    return (today - timedelta(days=refresh_days)).isoformat()


def fetch_recent_values(cutoff, existing):
    rows = _read_existing(LOG_FIELDS, match_date=f"gte.{cutoff}")
    expected = {key for key, row in existing.items() if str(row.get("match_date") or "") >= cutoff}
    if set(rows) != expected:
        raise ValueError("recent comparison does not match inventory")
    return rows


def _known(value):
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def plan_writes(out, existing, recent, cutoff):
    """Write new keys and genuine recent corrections; never send unmeasured fields."""
    if existing is None or recent is None:
        raise ValueError("comparison unavailable")
    write, seen = [], set()
    for row in out:
        key = _key(row)
        if key in seen:
            raise ValueError("duplicate candidate key")
        seen.add(key)
        payload = {f: row[f] for f in LOG_FIELDS if f in row and _known(row[f])}
        if key not in existing:
            write.append(payload)
            continue
        if str(row.get("match_date") or "") < cutoff:
            continue
        old = recent.get(key)
        if old is None or any(f not in old for f in LOG_FIELDS):
            raise ValueError("missing recent values for candidate")
        # The historical key is name/date-based. Never treat conflicting identities as corrections.
        if any(_known(old[f]) and f in payload and old[f] != payload[f]
               for f in ("match_date", "team", "league", "player_id")):
            continue
        # Keep prior provenance when a narrower source lacks a stored statistic.
        if any(_known(old[f]) and f not in payload for f in LOG_FIELDS if f in row and f != "source"):
            payload.pop("source", None)
        changes = {f: value for f, value in payload.items() if old[f] != value}
        if changes:
            # INSERT prechecks require a name even on the conflict-update path.
            write.append({**{f: old[f] for f in (*KEY_FIELDS, "player_name")}, **changes})
    return write


def sync_update(write):
    # PostgREST merges only columns in the explicit projection. Group masks so a
    # blank input never clears a stored field, even if it was filled after our read.
    batches = defaultdict(list)
    for row in write:
        batches[tuple(sorted(row))].append(row)
    written = 0
    for fields, rows in batches.items():
        for i in range(0, len(rows), 800):
            part = rows[i:i + 800]
            try:
                w = requests.post(f"{SB}/rest/v1/player_game_log?on_conflict=player_key,event_id",
                                  timeout=60, json=part, params={"columns": ",".join(fields)},
                                  headers={**H, "Content-Type": "application/json",
                                           "Prefer": "resolution=merge-duplicates,missing=default,return=minimal"})
            except requests.RequestException:
                print(f"WRITE_FAILED: {written}/{len(write)} acknowledged; request failed")
                return written, 1
            if not w.ok:
                try:
                    payload = w.json()
                    code = payload.get("code") if isinstance(payload, dict) else None
                except ValueError:
                    code = None
                if code == "53100" or w.status_code == 402:
                    print(f"::warning::CAPACITY_PAUSED: {written}/{len(write)} written; no retries or prune")
                    return written, 75
                print(f"WRITE_FAILED: {written}/{len(write)} written; HTTP {w.status_code}")
                return written, 1
            written += len(part)
    return written, 0

def main():
    if not SB or not SK:
        print("SUPABASE fehlt"); return 1
    try:
        rows = fetch_all()
    except QuotaPaused as e:
        print(f"::warning::CAPACITY_PAUSED: {e}"); return 75
    out = trim_rows(build_canonical(rows), int(os.getenv('GAME_LOG_MAX_GAMES', '25')), int(os.getenv('GAME_LOG_ACTIVE_DAYS', '60')))
    if not out:
        print("NO_CANDIDATES: no player history to sync")
        return 0
    try:
        cutoff = _cutoff()
        existing = fetch_existing_keys()
        if existing is None:
            raise ValueError("comparison inventory unavailable")
        recent = fetch_recent_values(cutoff, existing)
        write = plan_writes(out, existing, recent, cutoff)
    except QuotaPaused as e:
        print(f"::warning::CAPACITY_PAUSED: {e}")
        return 75
    except (ValueError, KeyError, TypeError, requests.RequestException):
        print("READ_FAILED: incomplete comparison; refusing writes")
        return 1
    run_start = datetime.now(timezone.utc).isoformat()
    for o in write:
        o["updated_at"] = run_start
    ok, status = sync_update(write)
    print(f"player_game_log: {ok}/{len(write)} Zeilen geschrieben (Soll gesamt {len(out)}, "
          f"uebersprungen {len(out) - len(write)})")
    if status:
        return status
    # Older keys are not deleted without a verified archive/restore.
    return 0


if __name__ == "__main__":
    sys.exit(main())
