import os, psycopg2
for l in ("V3","V2"):
    c=psycopg2.connect(os.environ[l+"_DATABASE_URL"],connect_timeout=15); cur=c.cursor()
    cur.execute("""select schemaname||'.'||relname, n_live_tup, pg_size_pretty(pg_total_relation_size(relid)) from pg_stat_user_tables
                   where schemaname not in ('auth','storage','realtime','supabase_migrations','vault','extensions','graphql','graphql_public','pgbouncer')
                   order by pg_total_relation_size(relid) desc limit 25""")
    for r in cur.fetchall(): print(l,*r)
    c.close()
