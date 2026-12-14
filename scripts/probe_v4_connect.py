import os, requests
url=os.environ["V2_SUPABASE_URL"].rstrip("/"); k=os.environ["V2_SUPABASE_SERVICE_KEY"]
h={"apikey":k,"Authorization":"Bearer "+k}
T=f"{url}/rest/v1/netrattler_match_history"
def n(q):
    r=requests.get(f"{T}?select=division&{q}&limit=1",headers={**h,"Prefer":"count=exact"},timeout=90); r.raise_for_status()
    return int(r.headers["content-range"].split("/")[-1])
vor=n("match_date=gte.2025-07-01"); print("V2 vorher:",vor)
if vor!=17230: print("ABBRUCH, nichts geloescht"); raise SystemExit(0)
for lo,hi in (("2025-07-01","2026-01-01"),("2026-01-01","2026-07-01"),("2026-07-01","2027-01-01")):
    r=requests.delete(f"{T}?match_date=gte.{lo}&match_date=lt.{hi}",headers={**h,"Prefer":"return=minimal"},timeout=180)
    print("geloescht",lo,hi,r.status_code)
print("V2 danach:",n("match_date=gte.2025-07-01"))
