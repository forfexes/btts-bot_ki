import hashlib
import unittest
from unittest.mock import Mock, patch

import netrattler_free_quota as Q
import netrattler_v2_migrate as R
import netrattler_v2_to_v3 as T


def dsn(ref, user="postgres", pool=False):
    host = ("aws-0-eu-west-2.pooler.supabase.com" if pool else
            f"db.{ref}.supabase.co")
    return f"postgresql://{user}:not-a-secret@{host}:5432/postgres"


def conn_for(size, *, readonly=True):
    c = Mock()
    c.cursor.return_value.fetchone.side_effect = [
        ("on" if readonly else "off",), (size,),
    ]
    return c


class FreeQuotaTests(unittest.TestCase):
    def setUp(self):
        self.refs = {n: a * 20 for n, a in (("v2", "a"), ("v3", "b"), ("v4", "c"))}
        self.env = {n.upper() + "_DATABASE_URL": dsn(r) for n, r in self.refs.items()}
        self.enterContext(patch.dict(Q.ROUTE_HASHES, {
            n: hashlib.sha256(r.encode()).hexdigest() for n, r in self.refs.items()
        }))
        self.enterContext(patch.dict(R.os.environ, self.env))

    def test_room_requires_two_read_only_checks(self):
        v2, v3 = conn_for(123_000_000), conn_for(222_000_000)
        connect = Mock(side_effect=[v2, v3])
        self.assertEqual(Q.require_free_headroom(connect, R._parse_dsn, env=self.env), 345_000_000)
        self.assertEqual([c.args for c in connect.call_args_list],
                         [("v2", self.env["V2_DATABASE_URL"]), ("v3", self.env["V3_DATABASE_URL"])])
        for conn in (v2, v3):
            conn.set_session.assert_called_once_with(readonly=True, autocommit=False)
            cur = conn.cursor.return_value
            self.assertEqual([c.args[0] for c in cur.execute.call_args_list], [
                "SET LOCAL statement_timeout = '8s'",
                "SHOW transaction_read_only",
                "SELECT pg_database_size(current_database())",
            ])
            conn.close.assert_called_once()

    def test_current_combined_size_and_borderline_page_are_blocked(self):
        for sizes in ((173_651_635, 450_754_227), (200_000_000, 249_000_000)):
            with self.subTest(sizes=sizes), self.assertRaisesRegex(Q.CapacityBlocked, "450 MB"):
                Q.require_free_headroom(Mock(side_effect=list(map(conn_for, sizes))), R._parse_dsn)

    def test_connection_missing_route_or_invalid_readonly_is_blocked(self):
        for conn in (Mock(side_effect=RuntimeError("do-not-log-secret")),
                     Mock(return_value=conn_for(123, readonly=False)),
                     Mock(return_value=conn_for(None))):
            with self.subTest(conn=conn), self.assertRaisesRegex(Q.CapacityBlocked, "size not verified"):
                Q.require_free_headroom(conn, R._parse_dsn)
        with patch.dict(R.os.environ, {"V2_DATABASE_URL": ""}):
            conn = Mock()
            with self.assertRaises(Q.CapacityBlocked):
                Q.require_free_headroom(conn, R._parse_dsn)
            conn.assert_not_called()

    def test_v4_writes_are_blocked_and_pooler_identity_is_checked(self):
        with self.assertRaises(Q.CapacityBlocked):
            R.check_target_write("v4", self.env["V2_DATABASE_URL"])
        ref = self.refs["v4"]
        Q.verify_target("v4", dsn(ref, user="postgres." + ref, pool=True), R._parse_dsn)
        with self.assertRaises(Q.CapacityBlocked):
            Q.verify_target("v4", dsn(ref, user="postgres." + self.refs["v2"]), R._parse_dsn)
        with patch.object(R, "require_free_headroom") as quota:
            with self.assertRaisesRegex(Q.CapacityBlocked, "unsupported archive destination"):
                R.check_target_write("v4", self.env["V4_DATABASE_URL"])
            quota.assert_not_called()

    def test_v4_never_falls_back_into_free(self):
        self.assertEqual(R.archive_candidates("v4", self.env), [])
        self.assertEqual(R.archive_candidates("v4", {**self.env, "V4_DATABASE_URL": ""}), [])

    def test_copy_aggregate_guard_runs_before_destination_or_source_access(self):
        with patch.dict(R.os.environ, {"TARGET": "v2"}), patch.object(R, "MODE", "copy"), patch.object(R, "DST_DSN", self.env["V2_DATABASE_URL"]), \
                patch.object(R, "SRC_URL", "https://source.invalid"), patch.object(R, "SRC_KEY", "dummy"), \
                patch.object(R, "require_free_headroom", side_effect=Q.CapacityBlocked), \
                patch.object(R, "dst") as dst, patch.object(R.requests, "get") as get:
            with self.assertRaises(Q.CapacityBlocked):
                R.main()
            dst.assert_not_called()
            get.assert_not_called()



    def test_direct_copy_stops_before_next_insert_when_combined_quota_changes(self):
        v2, v3 = Mock(), Mock()
        source = v2.cursor.return_value
        source.fetchall.return_value = [("source",), ("match_id",)]
        source.fetchmany.side_effect = [[("test", "1")], [("test", "2")]]
        v3.cursor.return_value.fetchone.return_value = ("odds_history",)
        with patch.dict(R.os.environ, {"MODE": "copy"}), \
                patch.object(T, "check_target_write") as initial, \
                patch.object(T, "connect", side_effect=[v2, v3]), \
                patch.object(T, "require_free_headroom", side_effect=[None, Q.CapacityBlocked]) as quota, \
                patch.object(T, "execute_values") as insert:
            with self.assertRaises(Q.CapacityBlocked):
                T.main()
            initial.assert_called_once()
            self.assertEqual(quota.call_count, 2)
            insert.assert_called_once()
            self.assertEqual(insert.call_args.args[2], [("test", "1")])
            v3.commit.assert_called_once()

    def test_count_does_not_require_capacity(self):
        with patch.dict(R.os.environ, {"MODE": "count"}), patch.object(T, "count_only") as count, \
                patch.object(T, "check_target_write") as guard:
            T.main()
            count.assert_called_once()
            guard.assert_not_called()


if __name__ == "__main__":
    unittest.main()
