"""V1-Zeilen vor 2025-07-01 nur LESEN und als SQLite exportieren (Loeschen passiert separat nach Pruefung)."""
import os, json, sqlite3, sys, time, requests
SB, SK = os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_KEY"]
H = {"apikey": SK, "Authorization": "Bearer " + SK, "Prefer": "count=exact"}
CUT = "2025-07-01"
TABLES = {"odds_history": "match_date,captured_date", "fplci_player_match": "match_date,match_id,player_id",
          "player_game_log": "match_date,player_key,event_id"}
db = sqlite3.connect("v1_before_2025-07-01.sqlite")
report = {}
for t, order in TABLES.items():
    db.execute(f"create table {t} (row json)")
    off, n, total = 0, 0, None
    while True:
        for k in range(5):
            r = requests.get(f"{SB}/rest/v1/{t}", headers=H, timeout=180,
                             params={"select": "*", "match_date": f"lt.{CUT}", "order": order, "offset": off, "limit": 1000})
            if r.status_code < 300:
                break
            time.sleep(20 * (k + 1))
        r.raise_for_status()
        if total is None:
            total = int(r.headers.get("content-range", "*/0").split("/")[-1])
        rows = r.json()
        db.executemany(f"insert into {t} values (?)", [(json.dumps(x, ensure_ascii=False),) for x in rows])
        n += len(rows); off += 1000
        if len(rows) < 1000:
            break
    db.commit()
    got = db.execute(f"select count(*) from {t}").fetchone()[0]
    report[t] = {"quelle": total, "archiv": got}
    print(t, report[t], flush=True)
db.close()
json.dump(report, open("report.json", "w"))
if any(v["quelle"] != v["archiv"] for v in report.values()):
    sys.exit("Anzahl stimmt nicht – kein Upload")
