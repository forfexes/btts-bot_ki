"""NETRATTLER Correct-Score: eigenes Modell + Backtest gegen echte Exact-Score-Quoten.

Modell: zeitgewichtete Angriffs-/Abwehrstaerke je Team (nur Spiele VOR dem Anstoss, Halbwertszeit 60 Tage,
Schrumpfung zum Ligaschnitt), Dixon-Coles-Korrektur fuer 0:0/1:0/0:1/1:1, gemischt mit margenfreier
Marktchance (Durchschnitt aller Buchmacher). Wette nur bei Value ueber Schwelle, Quote 6-25.
Keine Schreibzugriffe, nur Lesen + Bericht im Log."""
import math, os, collections, datetime as dt, requests

SB, SK = os.environ["SUPABASE_URL"].rstrip("/"), os.environ["SUPABASE_KEY"]
H = {"apikey": SK, "Authorization": "Bearer " + SK}


def get_all(table, select, extra=None):
    out, off = [], 0
    while True:
        p = {"select": select, "offset": off, "limit": 1000, **(extra or {})}
        r = requests.get(f"{SB}/rest/v1/{table}", headers=H, params=p, timeout=120)
        r.raise_for_status(); rows = r.json(); out += rows
        if len(rows) < 1000:
            return out
        off += 1000


HALF, K, RHO = 60.0, 8.0, -0.08


def tau(x, y, lh, la):
    if x == 0 and y == 0: return 1 - lh * la * RHO
    if x == 0 and y == 1: return 1 + lh * RHO
    if x == 1 and y == 0: return 1 + la * RHO
    if x == 1 and y == 1: return 1 - RHO
    return 1.0


def pois(k, l):
    return math.exp(-l) * l ** k / math.factorial(k)


def grid(lh, la, n=8):
    g = {f"{x}:{y}": pois(x, lh) * pois(y, la) * tau(x, y, lh, la) for x in range(n) for y in range(n)}
    s = sum(g.values()); return {k: v / s for k, v in g.items()}


print("lade Ergebnisse ...", flush=True)
res = get_all("match_results", "match_date,home_team,away_team,home_score,away_score,league,country",
              {"source": "eq.apifootball", "order": "match_date"})
res = [r for r in res if r["home_score"] is not None]
print("Spiele Historie", len(res), flush=True)
games_by_day = collections.defaultdict(list)
for r in res:
    games_by_day[r["match_date"]].append(r)

print("lade CS-Quoten ...", flush=True)
cs = get_all("netrattler_cs_odds", "fixture_id,captured_at,kickoff,league,country,home,away,books,ft_home,ft_away",
             {"order": "captured_at.desc"})
latest = {}
for c in cs:  # letzter Snapshot VOR Anstoss
    if c["ft_home"] is None:  # API-Football /odds liefert nur Vorspielquoten, auch beim Nachholen
        continue
    latest.setdefault(c["fixture_id"], c)
tests = sorted(latest.values(), key=lambda c: c["kickoff"])
print("Testspiele", len(tests), flush=True)

# zeitgewichtete Summen je (Liga, Team), chronologisch aufgebaut
team = collections.defaultdict(lambda: [0.0] * 5)  # w, gf, ga, n, last_day
league = collections.defaultdict(lambda: [0.0] * 3)  # w, hg, ag
days = sorted(games_by_day)


def decay(s, day):
    if s[4]:
        f = 0.5 ** ((day - s[4]) / HALF); s[0] *= f; s[1] *= f; s[2] *= f
    s[4] = day


def ordinal(d): return dt.date.fromisoformat(d).toordinal()


def lam(c):
    lk = (c["league"], c["country"]); L = league[lk]
    if L[0] < 30: return None
    mh, ma = L[1] / L[0], L[2] / L[0]; avg = (mh + ma) / 2
    th, ta = team[(lk, c["home"])], team[(lk, c["away"])]
    if th[3] < 5 or ta[3] < 5: return None
    def rate(t, val):  # geschrumpftes Verhaeltnis zum Ligaschnitt
        return (t[val] + K * avg) / (t[0] * 1 + K) / avg if t[0] else 1.0
    return mh * rate(th, 1) * rate(ta, 2), ma * rate(ta, 1) * rate(th, 2)


di, bets = 0, []
for c in tests:
    kd = c["kickoff"][:10]
    while di < len(days) and days[di] < kd:
        d = ordinal(days[di])
        for g in games_by_day[days[di]]:
            lk = (g["league"], g["country"]); L = league[lk]
            L[0] = L[0] * 0.999 + 1; L[1] = L[1] * 0.999 + g["home_score"]; L[2] = L[2] * 0.999 + g["away_score"]
            for name, gf, ga in ((g["home_team"], g["home_score"], g["away_score"]), (g["away_team"], g["away_score"], g["home_score"])):
                s = team[(lk, name)]; decay(s, d); s[0] += 1; s[1] += gf; s[2] += ga; s[3] += 1
        di += 1
    for s in (team[((c["league"], c["country"]), c["home"])], team[((c["league"], c["country"]), c["away"])]):
        if s[4]: decay(s, ordinal(kd))
    books = c["books"] or {}
    if len(books) < 3: continue
    # Markt: margenfreie Chance je Buchmacher, gemittelt; beste Quote fuer Auszahlung
    mk, best = collections.defaultdict(list), {}
    for b, sc in books.items():
        inv = {k: 1 / v for k, v in sc.items() if v > 1}; s = sum(inv.values())
        if s < 1.0: continue
        for k, v in inv.items(): mk[k].append(v / s)
        for k, v in sc.items():
            if v > best.get(k, 0): best[k] = v
    market = {k: sum(v) / len(books) for k, v in mk.items()}
    l = lam(c)
    model = grid(*l) if l else None
    actual = f'{c["ft_home"]}:{c["ft_away"]}'
    bets.append(dict(day=kd, model=model, market=market, best=best, actual=actual))

print("bewertbare Spiele", len(bets), "mit Modell", sum(1 for b in bets if b["model"]), flush=True)


def run(w, thr, lo=6, hi=25, perday=None, need_model=True):
    picks = []
    for b in bets:
        if need_model and not b["model"]: continue
        cand = []
        for k, o in b["best"].items():
            if not lo <= o <= hi or k not in b["market"]: continue
            p = (1 - w) * b["market"][k] + w * (b["model"] or {}).get(k, b["market"][k])
            ev = p * o - 1
            if ev > thr: cand.append((ev, k, o, b["day"], b["actual"]))
        if cand: picks.append(max(cand))
    if perday:
        byd = collections.defaultdict(list)
        for p in picks: byd[p[3]].append(p)
        picks = [x for v in byd.values() for x in sorted(v, reverse=True)[:perday]]
    if not picks: return 0, 0, 0, 0
    pnl = [(o - 1 if k == a else -1) for ev, k, o, d, a in picks]
    mid = sorted(p[3] for p in picks)[len(picks) // 2]
    h1 = [x for x, p in zip(pnl, picks) if p[3] < mid]; h2 = [x for x, p in zip(pnl, picks) if p[3] >= mid]
    roi = lambda v: 100 * sum(v) / len(v) if v else 0
    return len(picks), roi(pnl), roi(h1), roi(h2)


# Kalibrierung Modell vs. Markt (Log-Loss auf tatsaechlichem Ergebnis)
ll = collections.defaultdict(float); n = 0
for b in bets:
    if not b["model"] or b["actual"] not in b["market"]: continue
    n += 1
    for w in (0, 0.2, 0.4, 1):
        p = (1 - w) * b["market"][b["actual"]] + w * b["model"].get(b["actual"], 1e-6)
        ll[w] -= math.log(max(p, 1e-9))
print("LOGLOSS je Spiel (kleiner=besser), n=", n, {w: round(v / max(n, 1), 4) for w, v in ll.items()})
print("VARIANTE | Wetten | ROI % | 1. Haelfte | 2. Haelfte")
for w in (0, 0.2, 0.3, 0.4, 0.5, 1.0):
    for thr in (0.05, 0.10, 0.20):
        for pd in (None, 3):
            r = run(w, thr, perday=pd)
            print(f"CSB w={w} value>{thr:.2f} max/Tag={pd} | {r[0]} | {r[1]:+.1f} | {r[2]:+.1f} | {r[3]:+.1f}", flush=True)
