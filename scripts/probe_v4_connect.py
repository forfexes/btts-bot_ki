import os, requests
url=os.environ["V2_SUPABASE_URL"].rstrip("/"); k=os.environ["V2_SUPABASE_SERVICE_KEY"]
h={"apikey":k,"Authorization":"Bearer "+k}
T=f"{url}/rest/v1/netrattler_match_history"
def n(q):
    r=requests.get(f"{T}?select=division&{q}&limit=1",headers={**h,"Prefer":"count=exact"},timeout=90); r.raise_for_status()
    return int(r.headers["content-range"].split("/")[-1])
alt=n("match_date=lt.2025-07-01"); neu=n("match_date=gte.2025-07-01")
print("V2 vor 2025-07-01:",alt,"| ab 2025-07-01:",neu)
if alt!=113633:
    print("ABBRUCH: Zahl weicht vom Archiv (113633) ab, nichts geloescht"); raise SystemExit(0)
for y in range(2016,2026):
    lo,hi=f"{y}-01-01",(f"{y}-07-01" if y==2025 else f"{y+1}-01-01")
    r=requests.delete(f"{T}?match_date=gte.{lo}&match_date=lt.{hi}",headers={**h,"Prefer":"return=minimal"},timeout=180)
    print("geloescht",lo,"bis",hi,r.status_code)
print("V2 vor 2025-07-01 danach:",n("match_date=lt.2025-07-01"),"| ab 2025-07-01:",n("match_date=gte.2025-07-01"))
