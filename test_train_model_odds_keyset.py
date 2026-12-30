"""Synthetic PostgREST: keyset paging of odds_history == old OFFSET paging, minus OFFSET.

The fake server uses a non-codepoint collation for text (casefold first) for
ORDER BY and comparisons alike, NULLS LAST for match_date, and a tiny parser
for exactly the PostgREST filter grammar the loader emits.
"""
import random
from unittest.mock import Mock, patch

import unittest

import train_model as tm

KEYS = tm._ODDS_KEYS
TEXTS = ["A", "a", "ä", "B", "x,y", 'q"uote', "par(en)", "back\\slash", "dot.ted", "colon:", "Zed"]


def coll(value):
    return (0, "") if value is None else (1, (value.casefold(), value))


def order_key(row):
    md = row["match_date"]
    return ((1, "") if md is None else (0, md),) + tuple(coll(row[k])[1] for k in KEYS[1:])


def dataset(n, nulls=0, seed=7):
    rnd, rows, seen = random.Random(seed), [], set()
    while len(rows) < n + nulls:
        null = len(rows) >= n
        row = {"match_date": None if null else f"2026-{rnd.randint(1, 3):02d}-{rnd.randint(1, 5):02d}",
               "captured_date": f"2026-0{rnd.randint(1, 3)}-0{rnd.randint(1, 3)}",
               "source": rnd.choice(TEXTS), "match_id": str(rnd.randint(1, 4)), "market": rnd.choice(TEXTS[:4]),
               "bookmaker": rnd.choice(TEXTS), "selection": rnd.choice(TEXTS), "home_team": "H", "away_team": "A",
               "odds": round(rnd.uniform(1.1, 9), 2)}
        pk = tuple(row[k] for k in ("source", "match_id", "market", "bookmaker", "captured_date", "selection"))
        if pk not in seen:                      # table primary key
            seen.add(pk)
            rows.append(row)
    rnd.shuffle(rows)
    return rows


# ---------- minimal parser for the emitted or=(...) grammar ----------
def parse_or(text):
    pos = 0

    def expect(ch):
        nonlocal pos
        assert text[pos] == ch, (text, pos)
        pos += 1

    def value():
        nonlocal pos
        expect('"')
        out = []
        while text[pos] != '"':
            if text[pos] == "\\":
                pos += 1
            out.append(text[pos])
            pos += 1
        expect('"')
        return "".join(out)

    def term():
        nonlocal pos
        if text.startswith("and(", pos):
            pos += 4
            items = [term()]
            while text[pos] == ",":
                pos += 1
                items.append(term())
            expect(")")
            return ("and", items)
        col_end = text.index(".", pos)
        col, pos = text[pos:col_end], col_end + 1
        op_end = text.index(".", pos)
        op, pos = text[pos:op_end], op_end + 1
        return (op, col, value())

    expect("(")
    items = [term()]
    while text[pos] == ",":
        pos += 1
        items.append(term())
    expect(")")
    assert pos == len(text)
    return ("or", items)


def cmp_value(col, value):
    return value if col in ("match_date", "captured_date") else coll(value)[1]


def evaluate(node, row):
    kind = node[0]
    if kind == "or":
        return any(evaluate(n, row) for n in node[1])
    if kind == "and":
        return all(evaluate(n, row) for n in node[1])
    op, col, value = node
    if row[col] is None:
        return False                                    # SQL NULL comparison
    a, b = cmp_value(col, row[col]), cmp_value(col, value)
    return a == b if op == "eq" else a > b


class FakePostgrest:
    def __init__(self, rows, repeat_page=None, mutate=None, content_range=None):
        self.rows = sorted(rows, key=order_key)
        self.calls, self.repeat_page, self.mutate = [], repeat_page, mutate
        self.content_range = content_range   # callable(call_no, matching_total, body) -> header or None

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append(dict(params))
        out = list(self.rows)
        md = params.get("match_date")
        if md == "is.null":
            out = [r for r in out if r["match_date"] is None]
        elif md == "not.is.null":
            out = [r for r in out if r["match_date"] is not None]
        elif md:
            out = [r for r in out if r["match_date"] is not None and r["match_date"] >= md[4:]]
        if params.get("captured_date"):
            out = [r for r in out if r["captured_date"] >= params["captured_date"][4:]]
        if params.get("or"):
            tree = parse_or(params["or"])
            out = [r for r in out if evaluate(tree, r)]
        offset = int(params.get("offset", 0))
        page = out[offset:offset + int(params["limit"])]
        if self.repeat_page is not None and len(self.calls) == self.repeat_page:
            page = self.last
        self.last = page
        cols = params["select"].split(",")
        body = [{c: r[c] for c in cols} for r in page]
        if self.mutate:
            body = self.mutate(len(self.calls), body)
        headers = {}
        if self.content_range:
            value = self.content_range(len(self.calls), len(out), body)
            if value:
                headers["content-range"] = value
        return Mock(status_code=200, ok=True, json=Mock(return_value=body), headers=headers)


class ScriptedServer:
    """Returns fixed pages in call order (to test validation independent of filters)."""
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append(dict(params))
        body = self.pages.pop(0) if self.pages else []
        return Mock(status_code=200, ok=True, json=Mock(return_value=body), headers={})


def srow(i, match_date="2026-01-01", captured="2026-01-01", match_id=None):
    return {"match_date": match_date, "captured_date": captured, "source": "s", "match_id": match_id or f"{i:05d}",
            "market": "1x2", "bookmaker": "b", "selection": "home", "home_team": "H", "away_team": "A", "odds": 2.0}


def old_offset(server, limit_total):
    with patch.object(tm.requests, "get", side_effect=server.get):
        return tm._fetch_supabase_rows("odds_history", select=tm._ODDS_SELECT, order=tm._ODDS_ORDER,
                                       limit_total=limit_total)


def new_keyset(server, limit_total):
    with patch.object(tm.requests, "get", side_effect=server.get):
        return tm._fetch_odds_history_keyset(limit_total)


class OddsKeysetTests(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(tm, "SUPABASE_URL", "https://example.invalid"),
                  patch.object(tm, "SUPABASE_KEY", "k")):
            p.start()
            self.addCleanup(p.stop)

    def test_same_rows_same_order_as_offset_paging(self):
        for n, nulls, cap in ((2500, 0, 10**6),      # short last page
                              (3000, 0, 10**6),      # exact multiple: empty last page
                              (2300, 700, 10**6),    # NULL match_date rows come last, as before
                              (1000, 1000, 10**6),   # both phases end on page boundaries
                              (2300, 700, 2500),     # deliberate cap inside phase 1
                              (2300, 700, 2600),     # deliberate cap inside the NULL phase
                              (2300, 700, 3000),     # cap == total
                              (0, 0, 10**6), (0, 5, 10**6)):
            with self.subTest(n=n, nulls=nulls, cap=cap):
                rows = dataset(n, nulls)
                old = old_offset(FakePostgrest(rows), cap)
                server = FakePostgrest(rows)
                with patch("builtins.print") as printed:
                    new = new_keyset(server, cap)
                self.assertEqual(new, old)
                self.assertTrue(all(set(r) == set(tm._ODDS_SELECT.split(",")) for r in new))
                self.assertTrue(all("offset" not in c for c in server.calls))
                self.assertTrue(all(c["select"] == tm._ODDS_SELECT + ",captured_date,source,match_id"
                                    for c in server.calls))
                self.assertTrue(all(int(c["limit"]) <= 1000 for c in server.calls))
                if cap < n + nulls:
                    self.assertTrue(any("intentional training row cap" in str(c) for c in printed.call_args_list))

    def test_cursor_literals_with_reserved_characters_round_trip(self):
        cursor = {"match_date": "2026-01-01", "captured_date": "2026-01-02", "source": 'q"uote',
                  "match_id": "x,y", "market": "par(en)", "bookmaker": "back\\slash", "selection": "dot.ted"}
        last = parse_or(tm._odds_cursor_filter(cursor, KEYS))[1][-1][1]
        self.assertEqual(last[-1], ("gt", "selection", "dot.ted"))
        self.assertEqual(last[2], ("eq", "source", 'q"uote'))
        self.assertEqual(last[3], ("eq", "match_id", "x,y"))
        self.assertEqual(last[4], ("eq", "market", "par(en)"))
        self.assertEqual(last[5], ("eq", "bookmaker", "back\\slash"))

    def test_faulty_pages_fail_closed(self):
        for name, bad in (
                ("repeated page", dict(repeat_page=3)),
                ("oversized/duplicate", dict(mutate=lambda c, b: b + b[:1] if c == 2 else b)),
                ("null captured_date", dict(mutate=lambda c, b: [dict(r, captured_date=None) for r in b] if c == 1 else b)),
                ("bad match_date", dict(mutate=lambda c, b: [dict(r, match_date="01.01.2026") for r in b] if c == 1 else b)),
                ("missing cursor column", dict(mutate=lambda c, b: [{k: v for k, v in r.items() if k != "source"}
                                                                     for r in b] if c == 1 else b)),
                ("NULL row in phase 1", dict(mutate=lambda c, b: b[:-1] + [dict(b[-1], match_date=None)] if c == 1 else b))):
            with self.subTest(name), self.assertRaises(tm.TrainingReadError):
                new_keyset(FakePostgrest(dataset(3500, 200), **bad), 10**6)

    def test_misleading_short_page_without_total_is_caught_by_limit1_probe(self):
        rows = dataset(3500, 0)
        cut = lambda call, body: body[:-1] if call == 2 else body
        server = FakePostgrest(rows, mutate=cut)
        with self.assertRaisesRegex(tm.TrainingReadError, "not the proven end"):
            new_keyset(server, 10**6)
        probe = server.calls[-1]
        self.assertEqual(probe["limit"], 1)
        self.assertIn("or", probe)                     # narrow: strictly after the short page

    def test_true_end_needs_exactly_one_empty_probe_per_short_phase(self):
        server = FakePostgrest(dataset(2500, 300))
        new_keyset(server, 10**6)
        # Phase 1: 1000, 1000, 500 (short) + probe; phase 2: 300 (short) + probe.
        self.assertEqual([c["limit"] for c in server.calls], [1000, 1000, 1000, 1, 1000, 1])
        self.assertEqual([c["match_date"] for c in server.calls][-2:], ["is.null", "is.null"])

    def test_numeric_content_range_contradicting_short_or_empty_page_aborts(self):
        for name, header in (("short page", lambda call, total, body: f"0-{len(body) - 1}/{total + 1}"
                              if len(body) < 1000 and body else None),
                             ("empty page", lambda call, total, body: "*/5" if not body else None)):
            with self.subTest(name):
                server = FakePostgrest(dataset(2500 if name == "short page" else 3000, 0), content_range=header)
                with self.assertRaisesRegex(tm.TrainingReadError, "contradicts Content-Range"):
                    new_keyset(server, 10**6)
        # A consistent numeric total accepts the short page without a probe.
        ok = FakePostgrest(dataset(2500, 0), content_range=lambda call, total, body: f"0-{len(body)-1}/{total}"
                           if body else "*/0")
        self.assertEqual(len(new_keyset(ok, 10**6)), 2500)
        self.assertNotIn(1, [c["limit"] for c in ok.calls])

    def test_non_adjacent_duplicate_and_same_pk_with_changed_match_date(self):
        page1 = [srow(i) for i in range(1000)]
        page2 = [srow(i, match_date="2026-01-02") for i in range(1000, 2000)]
        cases = {
            "A,B,A": [page1, page2, [srow(5, match_date="2026-01-03")]],          # PK of page 1 again
            "same PK, later match_date": [page1, page1[:999] and
                                          [srow(i, match_date="2026-01-02") for i in range(1000, 1999)]
                                          + [srow(7, match_date="2026-01-02")]],
        }
        for name, pages in cases.items():
            with self.subTest(name), self.assertRaisesRegex(tm.TrainingReadError, "duplicate primary key"):
                new_keyset(ScriptedServer(pages), 10**6)

    def test_invalid_calendar_dates_and_date_regression(self):
        for name, page in (("Feb 30", [srow(1, match_date="2026-02-30")]),
                           ("month 13", [srow(1, captured="2026-13-01")]),
                           ("not ISO", [srow(1, match_date="2026-1-01")])):
            with self.subTest(name), self.assertRaisesRegex(tm.TrainingReadError, "invalid ISO date"):
                new_keyset(ScriptedServer([page]), 10**6)
        regress = [srow(1, match_date="2026-01-02"), srow(2, match_date="2026-01-01")]
        with self.assertRaisesRegex(tm.TrainingReadError, "date order regressed"):
            new_keyset(ScriptedServer([regress]), 10**6)

    def test_cap_stops_exactly_without_probe(self):
        server = FakePostgrest(dataset(3000, 200))
        with patch("builtins.print"):
            got = new_keyset(server, 2500)
        self.assertEqual(len(got), 2500)
        self.assertEqual([c["limit"] for c in server.calls], [1000, 1000, 500])

    def test_transport_and_http_errors_fail_closed(self):
        server = FakePostgrest(dataset(2500))
        first = server.get(None, params={"select": tm._ODDS_SELECT + ",captured_date,source,match_id",
                                         "order": tm._ODDS_ORDER, "limit": 1000, "match_date": "not.is.null"})
        with patch.object(tm.requests, "get", side_effect=[first, tm.requests.ReadTimeout("t")]):
            with self.assertRaisesRegex(tm.TrainingReadError, "no partial input"):
                tm._fetch_odds_history_keyset(10**6)
        with patch.object(tm.requests, "get", return_value=Mock(status_code=500, ok=False)):
            with self.assertRaises(tm.TrainingReadError):
                tm._fetch_odds_history_keyset(10**6)


if __name__ == "__main__":
    unittest.main()
