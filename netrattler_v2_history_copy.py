"""Kopiert netrattler_match_history (ab CUTOFF) von V2 nach V1 per REST. Bestehende V1-Zeilen bleiben unveraendert."""
import os, requests
CUTOFF = os.getenv("CUTOFF", "2025-07-01")
COLS = "division,match_date,home_team,away_team,ft_home,ft_away,ht_home,ht_away,source,created_at"
def hdr(k): return {"apikey": k, "Authorization": "Bearer " + k}
def main():
    v2 = os.environ["V2_SUPABASE_URL"].rstrip("/"); k2 = os.environ["V2_SUPABASE_SERVICE_KEY"]
    v1 = os.environ["SUPABASE_URL"].rstrip("/"); k1 = os.environ["SUPABASE_KEY"]
    dry = os.getenv("DRY_RUN", "true") == "true"
    off, got, sent = 0, 0, 0
    while True:
        r = requests.get(f"{v2}/rest/v1/netrattler_match_history?select={COLS}&match_date=gte.{CUTOFF}"
                         f"&order=match_date,division,home_team,away_team&limit=1000&offset={off}", headers=hdr(k2), timeout=60)
        r.raise_for_status(); rows = r.json()
        if not rows: break
        got += len(rows); off += len(rows)
        rows = [x for x in rows if x.get("division") and x.get("home_team") and x.get("away_team") and x.get("match_date")]
        if not dry and rows:
            w = requests.post(f"{v1}/rest/v1/netrattler_match_history?on_conflict=division,match_date,home_team,away_team",
                              headers={**hdr(k1), "Content-Type": "application/json", "Prefer": "resolution=ignore-duplicates,return=minimal"},
                              json=rows, timeout=120)
            w.raise_for_status(); sent += len(rows)
    print(f"V2 Zeilen ab {CUTOFF}: {got} | an V1 gesendet: {sent} | dry_run={dry}")
main()
