"""Legacy rotation selection regression: no cross-project fallback."""
import unittest

import netrattler_v2_migrate as M


class ArchiveTargetTests(unittest.TestCase):
    def test_candidates_return_only_the_explicit_target(self):
        env = {"TARGET": "v4", "V2_DATABASE_URL": "postgresql://u:p@h2/postgres",
               "V3_DATABASE_URL": "postgresql://u:p@h3/postgres",
               "V4_DATABASE_URL": "postgresql://u:p@h4/postgres"}
        self.assertEqual(M.archive_candidates(env=env), [])
        self.assertEqual([n for n, _ in M.archive_candidates("v3", env)], ["v3"])
        self.assertEqual(M.archive_candidates(env={**env, "V4_DATABASE_URL": "https://invalid"}), [])

    def test_full_or_unreachable_target_never_yields_another_project(self):
        self.assertIsNone(M.pick_archive([("v4", 440), ("v3", None), ("v2", 165)], 425))
        self.assertIsNone(M.pick_archive([("v4", None), ("v3", 200)], 425))
        self.assertIsNone(M.pick_archive([("v4", 300), ("v2", 165)], 425))
        self.assertEqual(M.pick_archive([("v3", 300), ("v2", 165)], 425), "v3")
        self.assertIsNone(M.pick_archive([], 425))


if __name__ == "__main__":
    unittest.main()
