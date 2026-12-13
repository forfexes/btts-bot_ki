"""Read-only REST reachability for V1 (SUPABASE_*) and V2 (V2_SUPABASE_*). No secrets printed."""
import os, requests
for label, url_env, key_envs in (("V1", "SUPABASE_URL", ("SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_KEY")),
                                 ("V2", "V2_SUPABASE_URL", ("V2_SUPABASE_SERVICE_KEY",)),
                                 ("V3", "V3_SUPABASE_URL", ("V3_SUPABASE_SERVICE_KEY",))):
    url = (os.getenv(url_env) or ("https://pqbfnfwnxdcofeufqeql.supabase.co" if label == "V3" else "")).strip().rstrip("/")
    key = next((os.getenv(k) for k in key_envs if os.getenv(k)), "")
    if not url or not key:
        print(label, "REST: URL oder Key nicht gesetzt"); continue
    try:
        r = requests.get(url + "/rest/v1/", headers={"apikey": key, "Authorization": "Bearer " + key}, timeout=20)
        paths = len((r.json() or {}).get("paths", {})) if r.ok else None
        print(label, "REST HTTP", r.status_code, "| host:", url.split("//")[-1].split(".")[0][:6] + "…", "| Tabellen/Pfade:", paths)
    except Exception as e:
        print(label, "REST FEHLER", type(e).__name__)
