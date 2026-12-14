import os, sys, datetime as d
sys.path.insert(0,".")
import netrattler_bigballs as b
print("BB enabled:", b.enabled())
for off in (0,1):
    day=(d.date.today()+d.timedelta(days=off)).isoformat()
    try:
        m=b.matches_for_date(day); print("BB",day,"Spiele:",len(m), "Beispiel-Felder:", sorted(m[0].keys())[:10] if m else [])
    except Exception as e: print("BB",day,"FEHLER",type(e).__name__)
