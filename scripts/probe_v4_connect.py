import os, psycopg2
c=psycopg2.connect(os.environ["V3_DATABASE_URL"],connect_timeout=15); cur=c.cursor()
cur.execute("set statement_timeout=60000")
cur.execute("select column_name from information_schema.columns where table_name='odds_history' and table_schema='public' order by ordinal_position")
print("cols",[r[0] for r in cur.fetchall()])
cur.execute("select min(match_date),max(match_date) from odds_history"); print("zeit",cur.fetchone())
cur.execute("select source,count(*) from odds_history group by 1 order by 2 desc limit 10"); print("source",cur.fetchall())
cur.execute("select market,count(*) from odds_history group by 1 order by 2 desc limit 20"); print("markt",cur.fetchall())
cur.execute("select count(*) from odds_history where market ilike '%corner%'"); print("ecken",cur.fetchone())
