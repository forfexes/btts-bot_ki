#!/usr/bin/env python3
"""READ-ONLY dry run: which scorer tips lack player_name and what would be filled (from tip_id / message_text).
No database writes. Writes scorer_backfill_report.csv."""
import csv, os
import requests
import netrattler_scorer_fields as F

url = os.environ["SUPABASE_URL"].rstrip("/")
key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
rows, start = [], 0
while True:
    r = requests.get(f"{url}/rest/v1/tips", timeout=60, headers={"apikey": key, "Authorization": f"Bearer {key}", "Range": f"{start}-{start + 999}"},
                     params={"select": "id,tip_id,match,message_text,player_name,player_team,prop_market", "pick_type": "eq.scorer",
                             "or": "(player_name.is.null,player_name.eq.)", "order": "id"})
    r.raise_for_status()
    batch = r.json()
    rows += batch
    if len(batch) < 1000:
        break
    start += 1000
out, filled = [], 0
for row in rows:
    f = F.scorer_fields({"match": row["match"]}, tip_id=row["tip_id"], message_text=row.get("message_text") or "")
    filled += bool(f["player_name"])
    out.append({"id": row["id"], "tip_id": row["tip_id"], "match": row["match"], "new_player_name": f["player_name"] or "", "new_player_team": f["player_team"] or "", "prop_market": f["prop_market"]})
with open("scorer_backfill_report.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0]) if out else ["id"])
    w.writeheader(); w.writerows(out)
print({"rows_without_name": len(rows), "name_recoverable": filled})
