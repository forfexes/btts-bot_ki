import os, requests
url=os.environ["V2_SUPABASE_URL"].rstrip("/"); k=os.environ["V2_SUPABASE_SERVICE_KEY"]
h={"apikey":k,"Authorization":"Bearer "+k}
def q(t,qs): return requests.get(f"{url}/rest/v1/{t}?{qs}",headers=h,timeout=60).json()
for t in ("netrattler_match_history","player_match_stats"):
    lo=q(t,"select=match_date&order=match_date.asc&limit=1"); hi=q(t,"select=match_date&order=match_date.desc&limit=1")
    print("V2",t,"von",lo[0]["match_date"],"bis",hi[0]["match_date"])
r=requests.get(f"{url}/rest/v1/player_match_stats?select=id&match_date=gte.2026-10-01&limit=1",headers={**h,"Prefer":"count=exact"},timeout=60)
print("V2 player_match_stats ab 2026-10-01:",r.headers.get("content-range"))
print("V2 stat_names:",sorted({x["stat_name"] for x in q("player_match_stats","select=stat_name&limit=2000")})[:25])
print("V2 sources:",sorted({x["source"] for x in q("player_match_stats","select=source&limit=2000")}))
