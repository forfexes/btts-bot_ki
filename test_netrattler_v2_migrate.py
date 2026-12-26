import contextlib
import io
import sys
import types
import unittest
from unittest.mock import Mock, patch

import netrattler_v2_migrate as R


def resp(body, count=None):
    r = Mock()
    r.json.return_value = body
    r.headers = {"content-range": f"0-0/{count}"} if count is not None else {}
    return r


class CopyOnlyMigrationTests(unittest.TestCase):
    def setUp(self):
        self.row = {column: None for column in R.COLS["odds_history"].split(",")}
        self.row.update(source="harvester", match_id="fixture-1", captured_date="2026-11-01")
        self.cur, self.conn = Mock(), Mock()
        self.cur.fetchone.return_value = (10 * R.MIB,)
        self.conn.cursor.return_value = self.cur
        self.insert = Mock(return_value=[(1,)])
        extras = types.ModuleType("psycopg2.extras")
        extras.execute_values = self.insert
        pg = types.ModuleType("psycopg2")
        pg.extras = extras
        self.enterContext(patch.dict(sys.modules, {"psycopg2": pg, "psycopg2.extras": extras}))
        self.enterContext(patch.dict(R.os.environ, {"V3_DATABASE_URL": "postgres://dummy", "TARGET": "v3", "HOT_DAYS": "1", "DRY_RUN": "false"}))
        self.enterContext(patch.object(R, "DST_DSN", ""))
        self.enterContext(patch.object(R, "SRC_URL", "https://stub.invalid"))
        self.enterContext(patch.object(R, "SRC_KEY", "stub"))
        self.enterContext(patch.object(R, "MODE", "rotate"))
        self.enterContext(patch.object(R, "dst", return_value=self.conn))
        # These legacy tests exercise copy behavior with a synthetic DSN.
        self.enterContext(patch.object(R, "verify_target"))
        self.enterContext(patch.object(R, "require_free_headroom"))
        self.enterContext(patch.object(R.requests, "delete", side_effect=AssertionError("delete called")))
        self.enterContext(patch.object(R.requests, "post", side_effect=AssertionError("source write called")))

    def run_job(self, *responses):
        out = io.StringIO()
        with patch.object(R.requests, "get", side_effect=responses) as get, contextlib.redirect_stdout(out):
            R.main()
        return get, out.getvalue()

    def test_rotate_real_mode_only_copies_and_verifies_actual_insert_count(self):
        get, out = self.run_job(resp([], 1), resp([self.row]), resp([]))
        self.assertEqual(self.insert.call_count, 1)
        args, kwargs = self.insert.call_args
        self.assertIn("on conflict do nothing returning 1", args[1])
        self.assertTrue(kwargs["fetch"])
        self.assertEqual(get.call_count, 3)
        self.assertIn("source=neq.football_data_co_uk", get.call_args.args[0])
        self.assertIn("rows newly inserted 1", out)
        self.assertIn("no restore verification", out)
        self.conn.close.assert_called_once()
        for c in self.cur.execute.call_args_list:
            self.assertNotRegex(c.args[0].lower().lstrip(), r"^(delete|drop|truncate|update)")

    def test_rotate_daily_no_deletes_even_for_existing_destination_rows(self):
        self.insert.return_value = []
        _, out = self.run_job(resp([], 1), resp([self.row]), resp([]))
        self.assertIn("rows newly inserted 0", out)
        self.assertIn("source retained", out)

    def test_rotate_dry_run_has_no_destination_connection(self):
        with patch.dict(R.os.environ, {"DRY_RUN": "true"}):
            get, out = self.run_job(resp([], 5))
        get.assert_called_once()
        R.dst.assert_not_called()
        self.insert.assert_not_called()
        self.assertIn("dry_run: True", out)

    def test_rotate_stops_on_filling_target_without_touching_source(self):
        self.cur.fetchone.side_effect = [(10 * R.MIB,), (10 * R.MIB,), (425 * R.MIB,)]
        with patch.object(R.requests, "get", side_effect=[resp([], 1), resp([self.row])]):
            with self.assertRaisesRegex(RuntimeError, "capacity guard"):
                R.main()
        self.insert.assert_not_called()
        self.conn.close.assert_called_once()

    def test_rotate_stops_on_source_count_mismatch(self):
        with patch.object(R.requests, "get", side_effect=[resp([], 2), resp([self.row]), resp([])]):
            with self.assertRaisesRegex(RuntimeError, "source count changed"):
                R.main()

    def test_forbidden_manual_mode_fails_closed(self):
        with patch.object(R, "MODE", "drop_dup"):
            with self.assertRaisesRegex(ValueError, "unsupported copy-only mode"):
                R.main()
        R.dst.assert_not_called()

    def test_unknown_manual_mode_cannot_fall_through_to_copy(self):
        with patch.object(R, "MODE", "typo"):
            with self.assertRaisesRegex(ValueError, "unsupported copy-only mode"):
                R.main()
        R.dst.assert_not_called()

    def test_retired_v4_target_rejected_before_any_connection(self):
        with patch.dict(R.os.environ, {"TARGET": "v4", "V4_DATABASE_URL": "postgres://dummy"}):
            with self.assertRaisesRegex(R.CapacityBlocked, "unsupported archive destination"):
                R.main()
        R.dst.assert_not_called()


class UriUserinfoTests(unittest.TestCase):
    """PostgreSQL URI userinfo gets decoded exactly once before kwargs connect."""

    def test_encoded_userinfo_reaches_connection_as_decoded_kwargs(self):
        uri = "postgresql://postgres%2Esynthetic:example%40%2521+%5B%5D@localhost:5432/postgres"
        pg = types.ModuleType("psycopg2")
        pg.connect = Mock(return_value=object())
        with patch.dict(sys.modules, {"psycopg2": pg}):
            self.assertIs(R.dst(uri), pg.connect.return_value)
        pg.connect.assert_called_once_with(
            connect_timeout=20, sslmode="require", user="postgres.synthetic",
            password="example@%21+[]", host="localhost", port=5432, dbname="postgres")

    def test_legacy_raw_characters_and_encoded_brackets(self):
        for encoded, expected in (("one+two", "one+two"),
                                  ("[raw@value]", "raw@value"),
                                  ("%5Babc%5D", "[abc]"),
                                  ("%2540", "%40"),
                                  ("100%", "100%")):
            with self.subTest(example=encoded):
                self.assertEqual(
                    R._parse_dsn("postgresql://postgres:" + encoded + "@localhost/postgres")[1],
                    expected)

    def test_invalid_decoded_unicode_and_nul_fail_closed(self):
        for encoded in ("%FF", "%00"):
            with self.subTest(example=encoded):
                self.assertIsNone(R._parse_dsn("postgresql://postgres:" + encoded + "@localhost/postgres"))
        self.assertIsNone(R._parse_dsn("not-a-postgresql-uri"))

    def test_decoded_user_still_checked_by_existing_route_gate(self):
        import hashlib
        import netrattler_free_quota as Q
        ref = "a" * 20
        other = "b" * 20
        with patch.dict(Q.ROUTE_HASHES, {"v2": hashlib.sha256(ref.encode()).hexdigest()}):
            Q.verify_target("v2", f"postgresql://postgres%2E{ref}:dummy@aws-0-eu-west-2.pooler.supabase.com/postgres", R._parse_dsn)
            with self.assertRaises(Q.CapacityBlocked):
                Q.verify_target("v2", f"postgresql://postgres%2E{other}:dummy@db.{ref}.supabase.co/postgres", R._parse_dsn)


if __name__ == "__main__":
    unittest.main()
