"""READ ONLY: fehlende Spielerstatistiken pro Liga (fplci_player_match), nichts wird geschrieben.

Pro Liga ein CSV mit den 15 juengsten ECHTEN Einsaetzen (minutes > 0) je Spieler und Statistik
(L15; aeltere Einsaetze fuellen nichts auf). Eine Statistik ist 'belegt', wenn die Quelle einen Wert
liefert (0 zaehlt nur, wenn die Quelle 0 liefert), sonst 'offen' und der Wert bleibt leer.
Unklare Zuordnungen (kein Spieler-ID, mehrere Spiele am selben Tag fuer denselben Spieler) kommen
getrennt in unclear.csv und werden nicht als belegt gezaehlt. Kein Telegram, keine API-Abrufe.
"""
import csv, os, re, sys, json
from collections import defaultdict
from datetime import datetime, timezone

STATS = ("tackles", "tackles_won", "fouls_committed", "fouls_drawn", "shots", "shots_on")
SELECT = "match_id,player_id,player_name,team,league,match_date,minutes,source," + ",".join(STATS)
SINCE = os.getenv("GAP_SINCE", "2025-07-01")
L = int(os.getenv("GAP_WINDOW", "15"))
COLUMNS = ["liga", "saison", "spiel_id", "datum", "spieler_id", "spieler", "team", "statistik", "wert", "quelle",
           "status", "l15_rang"]


def season_of(day):
    y, m = int(str(day)[:4]), int(str(day)[5:7])
    y = y if m >= 7 else y - 1
    return f"{y}/{str(y + 1)[2:]}"


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text or "unbekannt").lower()).strip("_") or "unbekannt"


def split_rows(rows):
    """-> (klare Einsaetze, unklare Zeilen mit Grund). Nur echte Einsaetze zaehlen."""
    real = [r for r in rows if (r.get("minutes") or 0) > 0 and r.get("match_date")]
    clear, unclear = [], []
    per_day = defaultdict(set)
    for r in real:
        if r.get("player_id") not in (None, ""):
            per_day[(str(r["player_id"]), r["match_date"])].add(str(r.get("match_id")))
    for r in real:
        pid = r.get("player_id")
        if pid in (None, ""):
            unclear.append((r, "ohne_spieler_id"))
        elif len(per_day[(str(pid), r["match_date"])]) > 1:
            unclear.append((r, "mehrere_spiele_am_selben_tag"))
        else:
            clear.append(r)
    return clear, unclear


def l15_rows(clear, window=L):
    by_player = defaultdict(list)
    for r in clear:
        by_player[str(r["player_id"])].append(r)
    out = []
    for rs in by_player.values():
        rs.sort(key=lambda r: (r["match_date"], str(r.get("match_id"))), reverse=True)
        for i, r in enumerate(rs[:window], 1):
            out.append((i, r))
    return out


def long_rows(l15):
    for rank, r in l15:
        for st in STATS:
            v = r.get(st)
            yield {"liga": r.get("league") or "unbekannt", "saison": season_of(r["match_date"]),
                   "spiel_id": r.get("match_id"), "datum": r["match_date"], "spieler_id": r["player_id"],
                   "spieler": r.get("player_name"), "team": r.get("team"), "statistik": st,
                   "wert": "" if v is None else v, "quelle": r.get("source") or "",
                   "status": "offen" if v is None else "belegt", "l15_rang": rank}


def summarize(rows_long):
    s = defaultdict(lambda: {"geprueft": 0, "belegt": 0, "offen": 0})
    for r in rows_long:
        k = (r["liga"], r["statistik"])
        s[k]["geprueft"] += 1
        s[k]["belegt" if r["status"] == "belegt" else "offen"] += 1
    return s


def fetch_all():
    import requests
    sb = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    rows, off = [], 0
    while True:
        r = requests.get(f"{sb}/rest/v1/fplci_player_match", headers=h, timeout=60, params={
            "select": SELECT, "order": "match_id.asc,player_id.asc", "limit": "1000", "offset": str(off),
            "match_date": f"gte.{SINCE}", "minutes": "gt.0"})
        if not r.ok:
            raise RuntimeError(f"lesen fehlgeschlagen {r.status_code}")
        part = r.json()
        if not part:
            return rows
        rows.extend(part)
        off += 1000


def write_csv(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main(rows=None, outdir=None):
    outdir = outdir or os.getenv("GAP_OUT", "gap_report")
    os.makedirs(outdir, exist_ok=True)
    rows = fetch_all() if rows is None else rows
    clear, unclear = split_rows(rows)
    rl = list(long_rows(l15_rows(clear)))
    by_liga = defaultdict(list)
    for r in rl:
        by_liga[r["liga"]].append(r)
    for liga, rs in by_liga.items():
        write_csv(os.path.join(outdir, f"liga_{slug(liga)}.csv"), rs, COLUMNS)
    write_csv(os.path.join(outdir, "unclear.csv"),
              [{"liga": r.get("league"), "saison": season_of(r["match_date"]), "spiel_id": r.get("match_id"),
                "datum": r["match_date"], "spieler_id": r.get("player_id"), "spieler": r.get("player_name"),
                "team": r.get("team"), "statistik": "", "wert": "", "quelle": r.get("source"), "status": why,
                "l15_rang": ""} for r, why in unclear], COLUMNS)
    summ = summarize(rl)
    write_csv(os.path.join(outdir, "uebersicht.csv"),
              [{"liga": k[0], "statistik": k[1], **v, "offen_pct": round(100 * v["offen"] / v["geprueft"], 1)}
               for k, v in sorted(summ.items())], ["liga", "statistik", "geprueft", "belegt", "offen", "offen_pct"])
    print(json.dumps({"ligen": len(by_liga), "l15_zeilen": len(rl), "unklar": len(unclear),
                      "stand": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "writes": "NONE", "telegram": "DISABLED"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
