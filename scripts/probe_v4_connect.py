import os, psycopg2
for l in ("V2","V3","V4"):
    u=os.getenv(l+"_DATABASE_URL") or ""
    if not u: print(l,"DB: nicht gesetzt"); continue
    try:
        c=psycopg2.connect(u,connect_timeout=15); cur=c.cursor()
        cur.execute("select current_database(), pg_size_pretty(pg_database_size(current_database()))")
        print(l,"DB OK",cur.fetchone()); c.close()
    except Exception as e:
        print(l,"DB FEHLER",type(e).__name__, str(e).split("\n")[0][:60].replace(u,"***"))
