import json,sqlite3,tempfile,unittest
from pathlib import Path
from netrattler_free_archive import build,normalize

class ArchiveTest(unittest.TestCase):
    def test_archive_dedup_and_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"src"; root.mkdir()
            (root/"LICENSE.md").write_text("CC0 1.0")
            row={"date":"2025-08-15","team1":"A","team2":"B","score":[2,0]}
            for s in ("2025","2025-26"):
                (root/s).mkdir()
                (root/s/"en.1.json").write_text(json.dumps({"matches":[row,row]}))
            p=Path(tmp)/"archive.sqlite"
            r=build(root,p,"a"*40)
            self.assertEqual(r["unique_matches"],1)
            self.assertEqual(r["evidence_rows"],2)
            self.assertEqual(r["observations"],4)
            self.assertTrue(r["verified"])
    def test_no_fabricated_scores(self):
        for s in (None,{"ht":[0,0]},[True,1],[-1,2]):
            self.assertIsNone(normalize({"date":"2025-08-15","team1":"A","team2":"B","score":s},"en.1","2025-26"))
    def test_result_conflict_not_publishable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"LICENSE.md").write_text("CC0")
            (root/"2025").mkdir()
            row={"date":"2025-08-15","team1":"A","team2":"B","score":[2,0]}
            (root/"2025/en.1.json").write_text(json.dumps({"matches":[row,{**row,"score":[1,0]}]}))
            p=root/"archive.sqlite"
            with self.assertRaises(ValueError): build(root,p,"a"*40)
            self.assertFalse(p.with_suffix(".manifest.json").exists())
if __name__=="__main__": unittest.main()
