"""Read-only: can GitHub reach V4 with V4_DATABASE_URL? Prints only host class and the result, never secrets."""
import os, re, socket
from urllib.parse import urlsplit
url = os.getenv("V4_DATABASE_URL", "")
print("secret gesetzt:", bool(url.strip()))
if not url.strip():
    raise SystemExit(0)
u = urlsplit(url)
host = u.hostname or ""
kind = "pooler" if "pooler.supabase.com" in host else ("direkt" if host.startswith("db.") and host.endswith(".supabase.co") else "anderer host")
print("scheme:", u.scheme, "| host-art:", kind, "| port:", u.port, "| user-form:", "postgres.<ref>" if (u.username or "").startswith("postgres.") else "postgres/anders")
ref = re.search(r"alhsljynycapnikeqrcy", url) is not None
print("projekt-ref V4 in URL:", ref)
try:
    infos = socket.getaddrinfo(host, u.port or 5432)
    print("DNS:", sorted({("IPv6" if i[0] == socket.AF_INET6 else "IPv4") for i in infos}))
except Exception as e:
    print("DNS Fehler:", type(e).__name__)
try:
    import psycopg2
    c = psycopg2.connect(url, connect_timeout=15)
    cur = c.cursor(); cur.execute("select 1, current_database()")
    print("VERBINDUNG OK:", cur.fetchone()); c.close()
except Exception as e:
    msg = str(e).replace(url, "<url>")
    print("VERBINDUNG FEHLER:", type(e).__name__, "|", re.sub(r"postgres(ql)?://\S+", "<url>", msg)[:200])
