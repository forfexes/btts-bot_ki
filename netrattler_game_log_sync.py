"""fplci_player_match (ESPN + FPL-Core-Insights) -> player_game_log (Quelle der Builder-Spielerwahrscheinlichkeiten).
Eine Zeile pro Spieler und Spieltag (Schluessel player_key + 'datum:player_key'). FPL liefert Kurznamen ('Haaland'),
ESPN volle Namen ('Erling Haaland'): FPL-Zeilen werden dem ESPN-Namen zugeordnet und mit ihm zu einer Zeile verschmolzen
(FPL liefert Tackles/Minuten/xG, ESPN den Rest). Alte Zeilen im frueheren Format (event_id ohne ':') werden nach
erfolgreichem Schreiben entfernt (abgeleitete Tabelle, jederzeit aus fplci_player_match neu aufbaubar)."""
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


def fetch_existing_keys():
    """{event_id: (player_key, match_date)} der vorhandenen Zeilen; None wenn nicht lesbar (dann Vollschreiben)."""
    out, off = {}, 0
    while True:
        r = requests.get(f"{SB}/rest/v1/player_game_log", headers=H, timeout=60, params={
            "select": "player_key,event_id,match_date", "order": "event_id.asc",
            "limit": "1000", "offset": str(off)})
        if not r.ok:
            return None
        part = r.json()
        if not part:
            return out
        for x in part:
            out[str(x.get("event_id"))] = (x.get("player_key"), str(x.get("match_date") or "")[:10])
        off += 1000


def plan_writes(out, existing, today=None, refresh_days=None):
    """Delta statt Vollschreiben: nur neue Schluessel und juengste Spiele (Statistik-Korrekturen) upserten.
    Ein Upsert aller ~200k Zeilen pro Lauf erzeugte ebenso viele tote Tupel (Tabellen-/Index-Bloat).
    Rueckgabe: (zu_schreiben, veraltete_event_ids)."""
    from datetime import date as _date, timedelta
    if existing is None:
        return list(out), []
    refresh_days = int(os.getenv("GAME_LOG_REFRESH_DAYS", "7")) if refresh_days is None else refresh_days
    today = today or datetime.now(timezone.utc).date()
    if isinstance(today, str):
        today = _date.fromisoformat(today)
    cutoff = (today - timedelta(days=refresh_days)).isoformat()
    wanted = {o["event_id"] for o in out}
    write = [o for o in out if o["event_id"] not in existing or str(o.get("match_date") or "")[:10] >= cutoff]
    stale = sorted(e for e in existing if e not in wanted)
    return write, stale


# Compare only the recent refresh slice, not the entire historical payload.
LOG_FIELDS = ("player_key,event_id,source,player_id,player_name,team,league,match_date,"
              "minutes,shots,sot,goals,assists,fouls_committed,fouls_won,tackles,"
              "yellow_cards,red_cards,saves,xg")
METRICS = set(LOG_FIELDS.split(",")[8:])


def refresh_candidates(supplied, existing):
    by_key = {}
    for row in existing:
        key = (row["player_key"], row["event_id"])
        if key in by_key:
            raise RuntimeError("duplicate refresh identity")
        by_key[key] = row
    delta = []
    for row in supplied:
        old = by_key.get((row["player_key"], row["event_id"]))
        if old is None:
            delta.append(row)
            continue
        def identity(value):
            return (str(value.get("player_id") or ""), value.get("team"),
                    value.get("league"), value.get("match_date"))
        # An event key is derived from name/date, not a provider match ID.
        # Do not update a collision or silently combine different source identities.
        if identity(row) != identity(old) or not identity(row)[0]:
            continue
        candidate = dict(row)
        for field in METRICS:
            if candidate.get(field) is None and old.get(field) is not None:
                candidate[field] = old[field]
        if not any(candidate.get(field) != old.get(field) for field in METRICS):
            # Provenance/timestamp changes alone do not justify a rewrite.
            continue
        if row.get("source") != old.get("source"):
            continue
        delta.append(candidate)
    return delta


def fetch_recent_log(cutoff):
    out, off = [], 0
    while True:
        r = requests.get(f"{SB}/rest/v1/player_game_log", headers=H, timeout=60,
                         params={"select": LOG_FIELDS, "match_date": "gte." + cutoff,
                                 "order": "event_id.asc,player_key.asc",
                                 "limit": "1000", "offset": str(off)})
        if not r.ok:
            raise RuntimeError(f"recent player log read failed: HTTP {r.status_code}")
        part = r.json()
        if not part:
            return out
        out.extend(part)
        off += len(part)


def sync_update(write):
    written = 0
    for i in range(0, len(write), 800):
        part = write[i:i + 800]
        try:
            w = requests.post(f"{SB}/rest/v1/player_game_log?on_conflict=player_key,event_id",
                              timeout=60, json=part,
                              headers={**H, "Content-Type": "application/json",
                                       "Prefer": "resolution=merge-duplicates,return=minimal"})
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
    from datetime import timedelta
    today = datetime.now(timezone.utc).date()
    days = int(os.getenv("GAME_LOG_REFRESH_DAYS", "7"))
    cutoff = (today - timedelta(days=days)).isoformat()
    existing = fetch_existing_keys()
    if existing is None:
        print("READ_FAILED: no existing-key inventory; refusing bulk writes and prune")
        return 1
    write, stale = plan_writes(out, existing, today=today, refresh_days=days)
    old_count = len(write)
    if any(o["event_id"] in existing for o in write):
        recent = fetch_recent_log(cutoff)
        keys = {(o["player_key"], o["event_id"]) for o in recent}
        if any((o["player_key"], o["event_id"]) not in keys for o in write
               if o["event_id"] in existing):
            print("READ_FAILED: inconsistent inventory; refusing bulk writes and prune")
            return 1
        write = refresh_candidates(write, recent)
    run_start = datetime.now(timezone.utc).isoformat()
    for o in write:
        o["updated_at"] = run_start
    print(f"DELTA: {len(write)} writes instead of {old_count} refresh candidates")
    ok, status = sync_update(write)
    print(f"player_game_log: {ok}/{len(write)} Zeilen geschrieben (Soll gesamt {len(out)}, "
          f"unveraendert/geschuetzt uebersprungen {len(out) - len(write)})")
    if status:
        return status
    if ok > 0 and len(out) > 1000 and os.getenv("GAME_LOG_PRUNE_OLD", "1") == "1":
        # Nicht mehr benoetigte Zeilen (abgeleitete Tabelle, neu aufbaubar) gezielt per event_id entfernen.
        removed_calls = bad = 0
        for i in range(0, len(stale), 60):
            chunk = stale[i:i + 60]
            inlist = ",".join('"' + k.replace('"', "") + '"' for k in chunk)
            d = requests.delete(f"{SB}/rest/v1/player_game_log", timeout=120, headers={**H, "Prefer": "return=minimal"},
                                params={"event_id": f"in.({inlist})"})
            removed_calls += 1
            bad += 0 if d.ok else 1
        print(f"veraltete Zeilen: {len(stale)}, Loesch-Pakete: {removed_calls}, Fehler: {bad}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
