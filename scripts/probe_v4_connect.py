"""Correct-Score Backtest auf echten Quoten (netrattler_cs_odds). Nur lesen."""
import os, math, requests, statistics as st
from collections import defaultdict
url=os.environ["SUPABASE_URL"].rstrip("/"); k=os.environ["SUPABASE_KEY"]; h={"apikey":k,"Authorization":"Bearer "+k}
rows=[];off=0
while True:
    r=requests.get(f"{url}/rest/v1/netrattler_cs_odds?select=fixture_id,captured_at,kickoff,league,books,ft_home,ft_away&ft_home=not.is.null&order=fixture_id,captured_at&limit=500&offset={off}",headers=h,timeout=120).json()
    if not r: break
    rows+=r; off+=len(r)
last={}
for x in rows:
    if x["captured_at"]<x["kickoff"] or x["fixture_id"] not in last: last[x["fixture_id"]]=x
games=list(last.values()); games.sort(key=lambda g:g["kickoff"])
print("CSB Spiele mit Quote+Endstand:",len(games))
def pois(l,n): return math.exp(-l)*l**n/math.factorial(n)
def dc(i,j,lh,la,rho=-0.08):
    if i==0 and j==0: return 1-lh*la*rho
    if i==0 and j==1: return 1+lh*rho
    if i==1 and j==0: return 1+la*rho
    if i==1 and j==1: return 1-rho
    return 1.0
grid=[0.2+0.05*i for i in range(77)]
bets=defaultdict(list)  # strategy -> [(odds,hit,date)]
calib=[]
for g in games:
    books={b:v for b,v in g["books"].items() if len(v)>=8}
    if len(books)<2: continue
    scores=set.intersection(*[set(v) for v in books.values()])
    if len(scores)<8: continue
    pm=defaultdict(float)
    for v in books.values():
        tot=sum(1/v[s] for s in scores)
        for s in scores: pm[s]+=(1/v[s])/tot/len(books)
    best={s:max(v[s] for v in books.values()) for s in scores}
    sc={s:tuple(map(int,s.split(":"))) for s in scores}
    # Poisson an Marktverteilung fitten (KL)
    bestfit=None
    for lh in grid:
        for la in grid:
            q={s:pois(lh,sc[s][0])*pois(la,sc[s][1])*dc(*sc[s],lh,la) for s in scores}
            z=sum(q.values()); kl=sum(pm[s]*math.log(pm[s]/(q[s]/z)) for s in scores if q[s]>0)
            if bestfit is None or kl<bestfit[0]: bestfit=(kl,lh,la,{s:q[s]/z for s in scores})
    pp=bestfit[3]
    res=f'{g["ft_home"]}:{g["ft_away"]}'
    day=g["kickoff"][:10]
    for s in scores:
        hit=int(s==res); o=best[s]
        calib.append((pm[s],hit))
        if 6<=o<=30:
            for t in (0.05,0.10,0.20):
                if pm[s]*o>1+t: bets[f"S0 Markt-Konsens x beste Quote >+{int(t*100)}%"].append((o,hit,day))
                if pp[s]*o>1+t: bets[f"S1 Poisson-Fit x beste Quote >+{int(t*100)}%"].append((o,hit,day))
                b=0.5*pm[s]+0.5*pp[s]
                if b*o>1+t: bets[f"S2 Mix 50/50 >+{int(t*100)}%"].append((o,hit,day))
    top=max(scores,key=lambda s:pm[s]); bets["B0 wahrscheinlichster Endstand (beste Quote)"].append((best[top],int(top==res),day))
dates=sorted({b[2] for v in bets.values() for b in v}); mid=dates[len(dates)//2] if dates else ""
def roi(v): return round(100*(sum(o*h for o,h,_ in v)-len(v))/len(v),1) if v else None
print("CSB Haelfte 1 bis",mid)
for name in sorted(bets):
    v=bets[name]; a=[x for x in v if x[2]<mid]; b=[x for x in v if x[2]>=mid]
    print(f"CSB {name}: Wetten {len(v)} Treffer {sum(x[1] for x in v)} Quote_mittel {round(st.mean(x[0] for x in v),2) if v else 0} ROI {roi(v)}% | H1 {roi(a)}% H2 {roi(b)}%")
for lo,hi in ((0,.05),(.05,.08),(.08,.11),(.11,.15),(.15,1)):
    c=[x for x in calib if lo<=x[0]<hi]
    if c: print(f"CSB Kalibrierung Markt {int(lo*100)}-{int(hi*100)}%: n {len(c)} Mittel {round(100*st.mean(x[0] for x in c),1)}% real {round(100*st.mean(x[1] for x in c),1)}%")
