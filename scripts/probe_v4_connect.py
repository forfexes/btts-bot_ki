import os, math, requests, collections
url=os.environ["SUPABASE_URL"].rstrip("/"); k=os.environ["SUPABASE_KEY"]; h={"apikey":k,"Authorization":"Bearer "+k}
rows=[];off=0
while True:
    r=requests.get(f"{url}/rest/v1/netrattler_match_history?select=division,match_date,home_team,away_team,ft_home,ft_away&match_date=gte.2025-07-01&order=match_date&limit=1000&offset={off}",headers=h,timeout=60).json()
    if not r: break
    rows+=r; off+=len(r)
rows=[x for x in rows if x["ft_home"] is not None and x["ft_away"] is not None]
print("CS Spiele:",len(rows))
def pois(l,n): return math.exp(-l)*l**n/math.factorial(n)
st=collections.defaultdict(lambda:[0,0,0,0]) # gf_home,ga_home,n_home | via dicts below
hist=collections.defaultdict(list)  # team -> [(gf,ga,is_home)]
lg=collections.defaultdict(lambda:[0,0,0])
res=[]
for x in rows:
    d,h_,a_,gh,ga=x["division"],x["home_team"],x["away_team"],int(x["ft_home"]),int(x["ft_away"])
    L=lg[d]
    if L[2]>=60 and len(hist[h_])>=8 and len(hist[a_])>=8:
        mh,ma=L[0]/L[2],L[1]/L[2]
        def rate(t,key):
            hs=hist[t][-12:]; return sum(g[key] for g in hs)/len(hs)
        avg=(mh+ma)/2
        lh=mh*(rate(h_,0)/avg)*(rate(a_,1)/avg)**1; la=ma*(rate(a_,0)/avg)*(rate(h_,1)/avg)
        lh=max(0.2,min(3.5,lh)); la=max(0.2,min(3.5,la))
        best=max(((i,j,pois(lh,i)*pois(la,j)) for i in range(7) for j in range(7)),key=lambda t:t[2])
        res.append((best[2],int((best[0],best[1])==(gh,ga)),best[0],best[1]))
    L[0]+=gh;L[1]+=ga;L[2]+=1
    hist[h_].append((gh,ga));hist[a_].append((ga,gh))
print("CS Prognosen:",len(res),"Trefferquote Top-Score:",round(100*sum(r[1] for r in res)/len(res),1),"%  mittlere Modellchance:",round(100*sum(r[0] for r in res)/len(res),1),"%")
for lo,hi in ((0,.10),(.10,.12),(.12,.14),(.14,.17),(.17,1)):
    b=[r for r in res if lo<=r[0]<hi]
    if b: print("CS Chance",int(lo*100),"-",int(hi*100),"% n",len(b),"real",round(100*sum(r[1] for r in b)/len(b),1),"%")
c=collections.Counter((r[2],r[3]) for r in res); print("CS haeufigste Tipps:",c.most_common(4))
