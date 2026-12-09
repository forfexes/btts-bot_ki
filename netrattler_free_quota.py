"""Fail-closed V2/V3 aggregate storage guard for the transfer jobs."""
import hashlib
import json
import os
import re
from contextlib import closing

MIB = 1024 * 1024
FREE_WRITE_CEILING = 450_000_000
FREE_TARGETS = frozenset(("v2", "v3"))
# SHA-256 of existing project routing references; no credentials.
ROUTE_HASHES = {
    "v2": "fffa697097390c881d986a05effd3fd118330b473fc539e4630de520856e4ebe",
    "v3": "50c6b3574c355498fe3cd91552f7290eeb95c78326c9a1bfe132ce060678c7aa",
    "v4": "40e9297f57feeb1966cdcb7ceb567e0de3ee63286a4832236a497158e0299aea",
}


class CapacityBlocked(RuntimeError):
    pass


def verify_target(target, dsn, parse):
    fields = parse(dsn)
    if target not in ROUTE_HASHES or not fields:
        raise CapacityBlocked("archive write stopped: database route could not be verified")
    user, _password, host, _port, _database = fields
    ref = re.fullmatch(r"db\.([a-z0-9]{20})\.supabase\.co", host)
    # The transfer connector can fall back from the direct host to the pooler.
    # A dotted login must be pinned to the same project on that fallback.
    if ref is not None and "." in user and user.rsplit(".", 1)[1] != ref[1]:
        raise CapacityBlocked("archive write stopped: pooler login does not match direct route")
    if ref is None and re.fullmatch(r"[a-z0-9-]+\.pooler\.supabase\.com", host):
        ref = re.fullmatch(r"[^.]+\.([a-z0-9]{20})", user)
    if not ref or hashlib.sha256(ref[1].encode()).hexdigest() != ROUTE_HASHES[target]:
        raise CapacityBlocked("archive write stopped: database route does not match target")


def require_free_headroom(connect, parse, rows=(), env=None):
    """Recheck both project sizes read-only before each Free destination write."""
    env = os.environ if env is None else env
    total = 0
    reserve = max(MIB, 4 * len(json.dumps(rows, ensure_ascii=False, default=str).encode()))
    for name in ("v2", "v3"):
        dsn = env.get(f"{name.upper()}_DATABASE_URL", "")
        verify_target(name, dsn, parse)
        try:
            with closing(connect(name, dsn)) as conn:
                conn.set_session(readonly=True, autocommit=False)
                with closing(conn.cursor()) as cur:
                    cur.execute("SET LOCAL statement_timeout = '8s'")
                    cur.execute("SHOW transaction_read_only")
                    if cur.fetchone() != ("on",):
                        raise CapacityBlocked("read-only size check not established")
                    cur.execute("SELECT pg_database_size(current_database())")
                    size = cur.fetchone()[0]
                    if type(size) is not int or size <= 0:
                        raise CapacityBlocked("invalid database size")
                    total += size
        except Exception:
            raise CapacityBlocked(f"Free quota: {name.upper()} size not verified; no transfer write") from None
    if total + reserve >= FREE_WRITE_CEILING:
        raise CapacityBlocked("Free quota: V2 and V3 plus write reserve reach 450 MB; no transfer write")
    return total
