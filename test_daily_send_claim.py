"""Gruppen-Auswertung/Gesamt-Statistik: hoechstens ein Versand pro UTC-Tag."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

SRC = Path(__file__).with_name("btts_bot.py").read_text(encoding="utf-8")
TREE = ast.parse(SRC)


def _load(get_rows, get_ok=True, post_ok=True):
    node = [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_claim_daily_send"]
    posts = []

    def post(url, **kw):
        posts.append(kw["json"])
        if post_ok:
            get_rows.append({"id": 1})
        return SimpleNamespace(ok=post_ok)

    g = {"datetime": datetime, "timezone": timezone, "DAILY_REPORT_HOUR_UTC": 8,
         "SUPABASE_URL": "https://sandbox", "SUPABASE_KEY": "x",
         "requests": SimpleNamespace(get=lambda *a, **k: SimpleNamespace(ok=get_ok, json=lambda: list(get_rows)),
                                     post=post)}
    exec(compile(ast.Module(node, []), "claim", "exec"), g)
    return g["_claim_daily_send"], posts


NOON = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)


def test_only_first_run_of_the_day_sends():
    claim, posts = _load([])
    assert claim("group_auswertung_sent", NOON) is True
    assert claim("group_auswertung_sent", NOON) is False
    assert posts == [{"info": {"probe": "stage", "name": "group_auswertung_sent", "day": "2026-12-10"}}]


def test_night_run_does_not_send():
    claim, posts = _load([])
    assert claim("group_auswertung_sent", NOON.replace(hour=1)) is False
    assert posts == []


def test_unreadable_or_unwritable_marker_does_not_send():
    assert _load([], get_ok=False)[0]("x", NOON) is False
    assert _load([], post_ok=False)[0]("x", NOON) is False


def test_effective_send_top_tips_is_gated():
    fn = [n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == "send_top_tips"][-1]
    assert "_claim_daily_send('group_auswertung_sent')" in ast.unparse(fn)
    glob = [n for n in TREE.body if isinstance(n, ast.FunctionDef)
            and n.name == "_send_global_daily_stats_only_to_stats_group"][-1]
    assert "_claim_daily_send('global_stats_sent')" in ast.unparse(glob)
