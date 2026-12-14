"""Fuellt regelmaessig Datenluecken in V1: Heim/Auswaerts im Game-Log und is_home in fplci_player_match.
Nur eindeutige Treffer (Logik in den SQL-Funktionen); nichts wird geraten oder ueberschrieben."""
import os, requests
sb = os.environ["SUPABASE_URL"].rstrip("/")
k = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_KEY"]
h = {"apikey": k, "Authorization": "Bearer " + k, "Content-Type": "application/json"}
since = os.getenv("SINCE_DATE") or ""
if not since:
    import datetime as d
    since = (d.date.today() - d.timedelta(days=int(os.getenv("SINCE_DAYS", "45")))).isoformat()
for fn in ("netrattler_fill_gl_sides_from_history", "netrattler_fill_is_home"):
    r = requests.post(f"{sb}/rest/v1/rpc/{fn}", headers=h, json={"p_since": since}, timeout=300)
    print(fn, "seit", since, "->", r.status_code, r.text[:80] if not r.ok else f"{r.json()} Zeilen gefuellt")
