import importlib
import os
import sys


def _mod(env):
    for k in ("TARGET", "V2_DATABASE_URL", "V3_DATABASE_URL", "V4_DATABASE_URL", "V2_SUPABASE_URL", "V2_SUPABASE_SERVICE_KEY"):
        os.environ.pop(k, None)
    os.environ.update(env)
    sys.modules.pop("netrattler_v2_migrate", None)
    return importlib.import_module("netrattler_v2_migrate")


def test_candidates_prefer_target_then_other_archives():
    m = _mod({"TARGET": "v4", "V2_DATABASE_URL": "postgresql://u:p@h2/postgres",
              "V3_DATABASE_URL": "postgresql://u:p@h3/postgres", "V4_DATABASE_URL": "postgresql://u:p@h4/postgres"})
    names = [n for n, _ in m.archive_candidates()]
    assert names == ["v4", "v3", "v2"]


def test_candidates_skip_missing_or_non_postgres_secrets():
    m = _mod({"TARGET": "v4", "V2_DATABASE_URL": "postgresql://u:p@h2/postgres", "V3_DATABASE_URL": "https://x.supabase.co",
              "V4_DATABASE_URL": "postgresql://u:p@h4/postgres"})
    assert [n for n, _ in m.archive_candidates()] == ["v4", "v2"]


def test_pick_archive_skips_full_and_unreachable():
    m = _mod({})
    assert m.pick_archive([("v4", 440), ("v3", None), ("v2", 165)], 425) == "v2"
    # target full: emptiest archive wins, not the next one that is nearly full itself
    assert m.pick_archive([("v4", 440), ("v3", 421), ("v2", 165)], 425) == "v2"
    assert m.pick_archive([("v4", 300), ("v2", 165)], 425) == "v4"
    assert m.pick_archive([("v4", 440), ("v2", 430)], 425) is None
