"""Read-only: can GitHub reach V2/V3/V4 with the *_DATABASE_URL secrets? No secrets printed."""
import os, re, socket
from urllib.parse import urlsplit
import psycopg2
for name in ("V2_DATABASE_URL", "V3_DATABASE_URL", "V4_DATABASE_URL"):
    url = os.getenv(name, "").strip()
    if not url:
        print(name, "NICHT GESETZT"); continue
    try:
        u = urlsplit(url); host = u.hostname or ""
        kind = "pooler" if "pooler.supabase.com" in host else ("direkt" if host.startswith("db.") else "anderer")
        c = psycopg2.connect(url, connect_timeout=15); cur = c.cursor()
        cur.execute("select current_database(), round(pg_database_size(current_database())/1048576.0)")
        print(name, "OK", kind, cur.fetchone()); c.close()
    except Exception as e:
        print(name, "FEHLER", kind if 'kind' in dir() else "", type(e).__name__, "|", re.sub(r"postgres(ql)?://\S+", "<url>", str(e))[:140].replace(url, "<url>"))
