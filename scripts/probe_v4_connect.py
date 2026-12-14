import os, requests
url=os.environ["V2_SUPABASE_URL"].rstrip("/"); k=os.environ["V2_SUPABASE_SERVICE_KEY"]
h={"apikey":k,"Authorization":"Bearer "+k}
def n(t,q=""):
    r=requests.get(f"{url}/rest/v1/{t}?select=*&{q}&limit=1",headers={**h,"Prefer":"count=exact"},timeout=90); r.raise_for_status()
    return r.headers["content-range"].split("/")[-1]
print("V2 match_history vor 2025-07-01:",n("netrattler_match_history","match_date=lt.2025-07-01"))
print("V2 match_history ab 2025-07-01:",n("netrattler_match_history","match_date=gte.2025-07-01"))
print("V2 player_match_stats gesamt:",n("player_match_stats"))
print("V2 player_match_stats vor 2025-07-01:",n("player_match_stats","match_date=lt.2025-07-01"))
