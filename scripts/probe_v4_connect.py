"""Read-only: Tabellen und Zeilenzahlen von V2/V3 per REST. Keine Schluessel im Log."""
import os, requests
for label, url_env, key_env, dflt in (("V2","V2_SUPABASE_URL","V2_SUPABASE_SERVICE_KEY",""),
                                      ("V3","V3_SUPABASE_URL","V3_SUPABASE_SERVICE_KEY","https://pqbfnfwnxdcofeufqeql.supabase.co")):
    url=(os.getenv(url_env) or dflt).strip().rstrip("/"); key=os.getenv(key_env) or ""
    h={"apikey":key,"Authorization":"Bearer "+key}
    try:
        spec=requests.get(url+"/rest/v1/",headers=h,timeout=20).json()
        for t in sorted(p.strip("/") for p in spec.get("paths",{}) if p!="/" and "rpc" not in p):
            r=requests.get(f"{url}/rest/v1/{t}?select=*&limit=1",headers={**h,"Prefer":"count=exact"},timeout=30)
            cnt=r.headers.get("content-range","?").split("/")[-1]
            cols=list(r.json()[0].keys())[:12] if r.ok and r.json() else []
            print(label,t,"rows",cnt,"cols",cols)
    except Exception as e:
        print(label,"FEHLER",type(e).__name__)
