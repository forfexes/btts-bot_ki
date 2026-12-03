"""ML-Modelle: abgeschnittener JSON-Body (HTTP 200) darf nicht alle Modelle eines Laufs kosten.

Live-Befund 2026-12-03 16:59 UTC: 'ML-Load-Error: Unterminated string ... (char 15088201)' ->
ganzer Tipp-Lauf ohne ML, alle Maerkte 0 Kandidaten."""
import ast
import json

SRC = open("btts_bot.py", encoding="utf-8").read()
TREE = ast.parse(SRC)


def _ns():
    names = {"_ml_get_json", "_ml_fetch_model_rows"}
    nodes = [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == 2
    logs = []
    ns = {"SUPABASE_URL": "https://x.test", "SUPABASE_KEY": "k", "requests": None,
          "log": lambda msg, level="INFO": logs.append((level, msg))}
    exec(compile(ast.Module(nodes, []), "ml", "exec"), ns)
    return ns, logs


class Resp:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.ok = body, status, status < 400

    def json(self):
        return json.loads(self.body)


class FakeHttp:
    """Liefert je model_name-Filter eine Antwortfolge; der erste Abruf von m1 ist abgeschnitten."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []

    def get(self, url, headers=None, params=None, timeout=None):
        key = params.get("model_name")
        self.calls.append(key)
        return self.script[key].pop(0)


def _row(name):
    return {"model_name": name, "model_data": "AAAA", "meta": {}}


def test_truncated_body_is_retried_per_model():
    ns, logs = _ns()
    http = FakeHttp({
        "not.like.player_*": [Resp(json.dumps([{"model_name": "m1"}, {"model_name": "m2"}]))],
        "eq.m1": [Resp('[{"model_name": "m1", "model_data": "AAA'), Resp(json.dumps([_row("m1")]))],
        "eq.m2": [Resp(json.dumps([_row("m2")]))],
    })
    rows = ns["_ml_fetch_model_rows"](http=http)
    assert [r["model_name"] for r in rows] == ["m1", "m2"]
    assert http.calls.count("eq.m1") == 2


def test_one_broken_model_does_not_drop_the_others():
    ns, logs = _ns()
    bad = Resp('[{"model_name": "m1", "model_data": "A')
    http = FakeHttp({
        "not.like.player_*": [Resp(json.dumps([{"model_name": "m1"}, {"model_name": "m2"}]))],
        "eq.m1": [bad, bad, bad],
        "eq.m2": [Resp(json.dumps([_row("m2")]))],
    })
    rows = ns["_ml_fetch_model_rows"](http=http)
    assert [r["model_name"] for r in rows] == ["m2"]
    assert any("m1 nicht ladbar" in m for _, m in logs)


def test_unreachable_listing_returns_none():
    ns, _ = _ns()
    http = FakeHttp({"not.like.player_*": [Resp("", 503)] * 3})
    assert ns["_ml_fetch_model_rows"](http=http) is None


def test_loader_uses_per_model_fetch():
    fn = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_ml_load_models")
    body = ast.get_source_segment(SRC, fn)
    assert "_ml_fetch_model_rows()" in body
    assert "r.json()" not in body
