import os, datetime as d, requests
ak=next(k.strip() for k in os.environ["API_FOOTBALL_KEYS"].replace("\n",",").split(",") if k.strip())
H={"x-apisports-key":ak}; B="https://v3.football.api-sports.io"
day=d.date.today().isoformat()
fx=requests.get(B+"/fixtures",headers=H,params={"date":day},timeout=40).json().get("response",[])
fx=[f for f in fx if f["fixture"]["status"]["short"]=="NS"]
print("CS NS-Spiele heute:",len(fx))
seen=set(); ok=0; tot=0; books=set(); sample=None
for f in fx:
    lid=f["league"]["id"]
    if lid in seen: continue
    seen.add(lid)
    if len(seen)>25: break
    r=requests.get(B+"/odds",headers=H,params={"fixture":f["fixture"]["id"],"bet":10},timeout=40).json().get("response",[])
    tot+=1
    if r:
        bs=r[0].get("bookmakers",[]); 
        if bs:
            ok+=1; books|={b["name"] for b in bs}
            vals=bs[0]["bets"][0]["values"]
            if not sample: sample=(f["league"]["name"],len(vals),[(v["value"],v["odd"]) for v in vals[:4]])
print("CS Ligen geprueft:",tot,"mit Quoten:",ok)
print("CS Buchmacher:",sorted(books))
print("CS Beispiel:",sample)
