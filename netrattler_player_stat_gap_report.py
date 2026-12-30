"""READ ONLY: fehlende Spielerstatistiken pro Liga (fplci_player_match), nichts wird geschrieben.

Pro Liga ein CSV mit maximal 15 beobachteten Einsaetzen (minutes > 0) je nativer Anbieter-Spieler-ID und Statistik
(L15; aeltere Einsaetze fuellen nichts auf). Eine Statistik ist 'belegt', wenn die Quelle einen Wert
liefert (0 zaehlt nur, wenn die Quelle 0 liefert), sonst 'offen' und der Wert bleibt leer.
Unklare Zuordnungen (kein Spieler-ID, mehrere Spiele am selben Tag fuer denselben Spieler) kommen
getrennt in unclear.csv und werden nicht als belegt gezaehlt. Keine Crosswalk-/Finalitaets- oder Vollstaendigkeitsfreigabe. Kein Telegram, keine Provider-Abrufe.
"""
import csv, os, re, sys, json, unicodedata
from collections import defaultdict
from datetime import date, datetime, timezone

STATS = ("tackles", "tackles_won", "fouls_committed", "fouls_drawn", "shots", "shots_on")
SELECT = "match_id,player_id,player_name,team,league,match_date,minutes,source," + ",".join(STATS)
SINCE = os.getenv("GAP_SINCE", "2025-07-01")
L = int(os.getenv("GAP_WINDOW", "15"))
APIF_STATS = {"tackles": "tackles", "fouls_committed": "fouls_committed", "fouls_drawn": "fouls_drawn",
              "shots": "shots", "shots_on": "shots_on"}
COLUMNS = ["liga", "saison", "spiel_id", "datum", "spieler_id", "spieler", "team", "statistik", "wert", "quelle",
           "status", "l15_rang", "historienquelle"]


def season_of(day):
    y, m = int(str(day)[:4]), int(str(day)[5:7])
    y = y if m >= 7 else y - 1
    return f"{y}/{str(y + 1)[2:]}"


def norm(text):
    t = unicodedata.normalize("NFKD", str(text or "").lower())
    return re.sub(r"[^a-z0-9]+", "", "".join(c for c in t if not unicodedata.combining(c)))


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text or "unbekannt").lower()).strip("_") or "unbekannt"


def _day(value):
    try:
        return type(value) is str and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _id(value):
    if type(value) is int:
        return str(value) if 0 < value < 2**63 else None
    if type(value) is str and re.fullmatch(r"[1-9][0-9]{0,18}", value) and int(value) < 2**63:
        return value
    return None


def _source(r):
    source = r.get("source")
    if source in (None, "", "fplci"):
        return "fplci"
    return source if source in ("espn", "apif") else None


def _identity(r):
    source, pid, day, fixture = _source(r), _id(r.get("player_id")), r.get("match_date"), r.get("match_id")
    if not source or not pid or not _day(day) or type(fixture) is not str or not fixture.isascii() or not 0 < len(fixture) <= 128 or any(c.isspace() for c in fixture):
        return None
    season = season_of(day) if source == "fplci" else ""
    if source == "apif" and (not fixture.startswith("apif:") or not _id(fixture[5:])):
        return None
    if source == "espn" and (not fixture.startswith("espn-") or not _id(fixture[5:])):
        return None
    if source == "fplci":
        y = int(day[:4]) - (int(day[5:7]) < 7)
        prefix = f"{y % 100:02d}-{(y+1) % 100:02d}-"
        if not fixture.startswith(prefix) or not re.fullmatch(r"(?:prem|champions-league|europa-league|conference-league|efl-cup|fa-cup)-.+-vs-.+", fixture[len(prefix):]):
            return None
    return (source, season, pid), fixture


def _count(v):
    return type(v) in (int, float) and 0 <= v <= 1000 and int(v) == v


def _minutes(v):
    return type(v) in (int, float) and 0 < v <= 180


def unique_games(rows):
    """Observed source-native game cohorts, not distinct people; never merge namespaces.

    Same-day ambiguity anywhere in the supplied window holds the whole cohort
    (including conflicts older than L15): no claim of stable historical identity.
    NULL/empty source uses only the existing FPLCI convention and native slug.
    """
    groups, unclear, blocked = defaultdict(list), [], set()
    fixture_context = defaultdict(set)
    as_of = datetime.now(timezone.utc).date().isoformat()
    for r in rows:
        identity = _identity(r)
        day = r.get("match_date")
        if not identity:
            unclear.append((r, "native_identitaet_fehlt"))
            # Unidentified fixture for otherwise known player can obscure L15.
            p, pid = _source(r), _id(r.get("player_id"))
            # An omitted source only has the existing FPLCI convention;
            # never withhold a FPLCI ID on the strength of a malformed
            # source-less ESPN/APIF fixture. An explicit source can veto.
            explicit = r.get("source") not in (None, "")
            fixture = r.get("match_id")
            foreign = type(fixture) is str and fixture.startswith(("espn-", "apif:"))
            if p and pid and (p != "fplci" or _day(day)) and (explicit or not foreign):
                blocked.add((p, season_of(day) if p == "fplci" else "", pid))
            continue
        cohort, fixture = identity
        if day >= as_of:
            continue
        fixture_context[(cohort[0], cohort[1], fixture)].add(day)
        minutes = r.get("minutes")
        if type(minutes) in (int, float) and minutes == 0:
            continue
        if not _minutes(minutes) or not norm(r.get("player_name")) or not norm(r.get("team")) or not norm(r.get("league")):
            unclear.append((r, "einsatz_oder_kontext_unbelegt"))
            blocked.add(cohort)
            continue
        if any(v is not None and not _count(v) for v in (r.get(st) for st in STATS)) or (
                _count(r.get("shots")) and _count(r.get("shots_on")) and r["shots_on"] > r["shots"]):
            unclear.append((r, "ungueltige_statistik"))
            blocked.add(cohort)
            continue
        groups[(cohort, fixture)].append(r)
    days = defaultdict(set)
    accepted = []
    for (cohort, fixture), rs in groups.items():
        if any(r != rs[0] for r in rs[1:]):
            unclear.extend((r, "native_duplikat_widerspruch") for r in rs)
            blocked.add(cohort)
            continue
        r=rs[0]
        days[(cohort,r["match_date"])].add(fixture)
        accepted.append((cohort,r))
    blocked.update(c for (c,_), fixtures in days.items() if len(fixtures)>1)
    bad_fixtures = {key for key, values in fixture_context.items() if len(values) != 1}
    blocked.update(cohort for cohort, r in accepted
                   if (cohort[0], cohort[1], r["match_id"]) in bad_fixtures)
    clear=[]
    for cohort,r in accepted:
        if cohort in blocked:
            unclear.append((r,"native_kohorte_ungeklaert"))
        else:
            out=dict(r)
            out["source"] = cohort[0]
            out["sources"] = [cohort[0]]
            clear.append(out)
    return clear, unclear


def split_rows(rows):
    return unique_games(rows)


def apif_index(apif_rows):
    """Separate donor evidence, uniquely identified by API-Football native IDs."""
    idx = defaultdict(list)
    for r in apif_rows:
        fid, pid = _id(r.get("fixture_id")), _id(r.get("player_id"))
        if fid and pid:
            idx[(fid,pid)].append(r)
    return {k:rs[0] for k,rs in idx.items() if len(rs)==1}


def l15_rows(clear, window=L):
    by_player=defaultdict(list)
    for r in clear:
        identity=_identity(r)
        if identity:
            by_player[identity[0]].append(r)
    out=[]
    for rs in by_player.values():
        rs.sort(key=lambda r:(r["match_date"],r["match_id"]),reverse=True)
        out.extend(enumerate(rs[:window],1))
    return out


def observed_cohort_counts(l15, window=L):
    """Count observed provider-native cohorts, not unique persons or verified finals."""
    cohort_games = defaultdict(int)
    for _, row in l15:
        identity = _identity(row)
        if identity:
            cohort_games[identity[0]] += 1
    out = defaultdict(lambda: {"observed_cohorts": 0, "window_filled": 0, "window_underfilled": 0})
    for cohort, count in cohort_games.items():
        report = out[cohort[0]]
        report["observed_cohorts"] += 1
        report["window_filled" if count == window else "window_underfilled"] += 1
    return dict(out)


def _exact_apif(r, apif):
    identity=_identity(r)
    if not identity or identity[0][0]!="apif":
        return None
    cand=apif.get((identity[1][5:],identity[0][2]))
    if cand is None or any(type(r.get(k)) is not str or not r[k].strip() or r[k] != cand.get(k)
                           for k in ("match_date","player_name","team")):
        return None
    if not _minutes(r.get("minutes")) or not _minutes(cand.get("minutes")) or cand["minutes"]!=r["minutes"]:
        return None
    if any(cand.get(st) is not None and not _count(cand[st]) for st in APIF_STATS):
        return None
    if any(r.get(st) is not None and cand.get(st) is not None and r[st]!=cand[st] for st in APIF_STATS):
        return None
    # Check shot relation even when each field comes from a different retained table.
    s,t=(r.get(st) if r.get(st) is not None else cand.get(st) for st in ("shots","shots_on"))
    if _count(s) and _count(t) and t>s:
        return None
    return cand


def long_rows(l15, apif=None):
    apif = apif or {}
    for rank, r in l15:
        cand = _exact_apif(r, apif)
        for st in STATS:
            v, status, src = r.get(st) if _count(r.get(st)) else None, "offen", ""
            if _count(v):
                status, src = "bekannt", r.get(st + "_src") or "|".join(r.get("sources") or [])
            elif cand is not None and st in APIF_STATS and _count(cand.get(APIF_STATS[st])):
                v, status, src = cand[APIF_STATS[st]], "nachfuell_kandidat", "apif_player_match"
            yield {"liga": r.get("league") or "unbekannt", "saison": season_of(r["match_date"]),
                   "spiel_id": r.get("match_id"), "datum": r["match_date"], "spieler_id": r.get("player_id") or "",
                   "spieler": r.get("player_name"), "team": r.get("team"), "statistik": st,
                   "wert": "" if v is None else v, "quelle": src, "status": status, "l15_rang": rank, "historienquelle": _source(r)}


def summarize(rows_long):
    s = defaultdict(lambda: {"geprueft": 0, "bekannt": 0, "nachfuell_kandidat": 0, "offen": 0})
    for r in rows_long:
        k = (r["liga"], r["statistik"], r["historienquelle"])
        s[k]["geprueft"] += 1
        s[k][r["status"]] += 1
    return s


def _db_int(v):
    if type(v) is str and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,18})",v):
        v=int(v)
    if type(v) is not int or not -(2**63)<=v<2**63:
        raise RuntimeError("invalid raw primary key")
    return v


def _fetch_table(table, fields, group_col, *, positive_only=False):
    """Observed complete-count inventory; separate REST pages not transactional."""
    import requests
    sb=(os.getenv("SUPABASE_URL") or "").rstrip("/")
    key=os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    h={"apikey":key,"Authorization":f"Bearer {key}"}
    params={"select":fields,"order":f"{group_col}.asc,player_id.asc","match_date":f"gte.{SINCE}"}
    if positive_only:
        params["minutes"]="gt.0"
    rows,off,total,last_size=[],0,None,None
    closed,last_group,last_pid=set(),None,None
    while True:
        exact=total is None or total-off<=last_size
        limit=1000 if total is None else min(1000,total-off-(not exact))
        r=requests.get(f"{sb}/rest/v1/{table}",headers={**h,"Prefer":"count=exact"} if exact else h,
                       timeout=60,params={**params,"limit":str(limit),"offset":str(off)})
        if r.status_code not in (200,206):
            raise RuntimeError(f"raw inventory HTTP {r.status_code}")
        part=r.json()
        cr=r.headers.get("Content-Range")
        if not isinstance(part,list) or len(part)>limit or type(cr) is not str:
            raise RuntimeError("malformed raw inventory page")
        if not part:
            if off==0 and cr=="*/0": return rows
            raise RuntimeError("raw inventory ended before exact count")
        match=re.fullmatch(r"([0-9]{1,12})-([0-9]{1,12})/([0-9]{1,12}|\*)",cr)
        if match is None:
            raise RuntimeError("raw inventory Content-Range required")
        first,last=map(int,match.groups()[:2])
        page_total=int(match.group(3)) if match.group(3)!="*" else None
        if exact and page_total is None:
            raise RuntimeError("raw inventory exact count required")
        if total is None: total=page_total
        if first!=off or last!=off+len(part)-1 or last>=total or (page_total is not None and page_total!=total):
            raise RuntimeError("raw inventory range or total inconsistent")
        for row in part:
            if not isinstance(row,dict): raise RuntimeError("invalid raw primary key")
            group=row.get(group_col)
            if group_col=="match_id":
                if type(group) is not str: raise RuntimeError("invalid raw primary key")
            else:
                group=_db_int(group)
            pid=_db_int(row.get("player_id"))
            if group!=last_group:
                if group in closed or (group_col=="fixture_id" and last_group is not None and group<=last_group):
                    raise RuntimeError("raw inventory group order inconsistent")
                if last_group is not None: closed.add(last_group)
                last_group,last_pid=group,pid
            else:
                if pid<=last_pid: raise RuntimeError("raw inventory primary key order or duplicate")
                last_pid=pid
        rows.extend(part)
        last_size=len(part)
        off+=last_size
        if off==total:
            if not exact or page_total!=total:
                raise RuntimeError("raw inventory final exact count missing")
            return rows


def fetch_all():
    return _fetch_table("fplci_player_match",SELECT,"match_id",positive_only=True)


def fetch_apif():
    return _fetch_table("apif_player_match",
                        "fixture_id,player_id,player_name,team,match_date,minutes,tackles,fouls_committed,fouls_drawn,shots,shots_on",
                        "fixture_id")


def write_csv(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main(rows=None, outdir=None, apif_rows=None):
    outdir = outdir or os.getenv("GAP_OUT", "gap_report")
    if os.path.isdir(outdir) and os.listdir(outdir):
        raise RuntimeError("output directory must be empty to prevent stale CSVs")
    rows = fetch_all() if rows is None else rows
    apif = apif_index(fetch_apif() if apif_rows is None else apif_rows)
    clear, unclear = split_rows(rows)
    os.makedirs(outdir, exist_ok=True)
    l15 = l15_rows(clear)
    rl = list(long_rows(l15, apif))
    by_liga = defaultdict(list)
    for r in rl:
        by_liga[r["liga"]].append(r)
    for liga, rs in by_liga.items():
        write_csv(os.path.join(outdir, f"liga_{slug(liga)}.csv"), rs, COLUMNS)
    write_csv(os.path.join(outdir, "unclear.csv"),
              [{"liga": r.get("league"), "saison": season_of(r["match_date"]) if _day(r.get("match_date")) else "", "spiel_id": r.get("match_id"),
                "datum": r.get("match_date"), "spieler_id": r.get("player_id"), "spieler": r.get("player_name"),
                "team": r.get("team"), "statistik": "", "wert": "", "quelle": r.get("source"), "status": why,
                "l15_rang": "", "historienquelle": _source(r)} for r, why in unclear], COLUMNS)
    summ = summarize(rl)
    write_csv(os.path.join(outdir, "uebersicht.csv"),
              [{"liga": k[0], "statistik": k[1], "historienquelle": k[2], **v, "offen_pct": round(100 * v["offen"] / v["geprueft"], 1)}
               for k, v in sorted(summ.items())], ["liga", "statistik", "historienquelle", "geprueft", "bekannt", "nachfuell_kandidat", "offen", "offen_pct"])
    print(json.dumps({"ligen": len(by_liga), "l15_zeilen": len(rl), "unklar": len(unclear), "apif_eindeutig": len(apif),
                      "stand": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "scope": "source-native observed positive-minute histories; not crosswalk or finality proof",
                      "window": L, "observed_cohorts_by_source": observed_cohort_counts(l15), "writes": "NONE", "telegram": "DISABLED"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
