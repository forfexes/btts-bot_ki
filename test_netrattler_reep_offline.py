"""Synthetic REEP contract tests. No provider calls or actual release data."""
import unittest
from netrattler_reep_offline import audit
P="rp"+"a"*14
P2="rp"+"b"*14
OLD="rp"+"c"*14
COACH="rc"+"d"*14
M={"schema":"v1","license":"CC0-1.0","release_stamp":"synthetic",
   "source_as_of":"2026-12-18T12:00:00Z",
   "namespace_types":[dict(provider="transfermarkt",namespace="spieler",entity_types=["player"]),
                      dict(provider="transfermarkt",namespace="trainer",entity_types=["coach"])]}
NOW="2026-12-20T00:00:00+00:00"

def ent(r=P, t="player", status="active"):
    return dict(reep_id=r,entity_type=t,status=status)
def bridge(x="007", p="transfermarkt", n="spieler", r=P, **kw):
    return dict(provider=p,namespace=n,external_id=x,reep_id=r,
                rung="first-party",upstream_status=None) | kw
def red(old=OLD,new=P):
    return dict(from_id=old,to_id=new)

class OfflineTests(unittest.TestCase):
    def run_audit(self, bs=(), es=(ent(),), rs=(), m=M):
        v=audit(m,es,bs,rs,observed_at=NOW)
        self.assertFalse(v["production_eligible"])
        return v["counts"]
    def test_valid_distinct_namespaces(self):
        c=self.run_audit([bridge(),bridge(n="trainer",r=COACH)],
                         [ent(),ent(COACH,"coach")])
        self.assertEqual(c["structurally_unambiguous_keys"],2)
    def test_literal_external_ids(self):
        c=self.run_audit([bridge(),bridge("7",r=P2)],[ent(),ent(P2)])
        self.assertEqual(c["structurally_unambiguous_keys"],2)
    def test_duplicate_and_ambiguous(self):
        c=self.run_audit([bridge(),bridge(),bridge(r=P2)],[ent(),ent(P2)])
        self.assertEqual(c["duplicate_provider_key_groups"],1)
        self.assertEqual(c["one_to_many_provider_key_groups"],1)
        self.assertEqual(c.get("structurally_unambiguous_keys",0),0)
    def test_reverse_multiple(self):
        c=self.run_audit([bridge(),bridge("7")])
        self.assertEqual(c["reverse_multiple_id_groups"],1)
        self.assertEqual(c.get("structurally_unambiguous_keys",0),0)
    def test_redirect(self):
        self.assertEqual(self.run_audit([bridge(r=OLD)],rs=[red()])["structurally_unambiguous_keys"],1)
    def test_invalid_redirects(self):
        for rs in ([red(),red()], [red(new=COACH)], [red(new=OLD)],
                   [red(new=P2)], [red(new=P2),red(P2,OLD)]):
            with self.subTest(rs=rs):
                c=self.run_audit([bridge(r=OLD)],rs=rs)
                self.assertEqual(c["unresolved_bridge_rows"],1)
    def test_active_redirect_conflict(self):
        c=self.run_audit([bridge(r=OLD)],[ent(),ent(OLD)],rs=[red()])
        self.assertEqual(c["unresolved_bridge_rows"],1)
    def test_entity_type_and_duplicate(self):
        for es in ([ent(t="coach")],[ent(),ent()],[ent(status="retired")]):
            self.assertEqual(self.run_audit([bridge()],es)["unresolved_bridge_rows"],1)
    def test_non_current_or_invalid_bridge(self):
        for b in (bridge(upstream_status="removed"),bridge(upstream_status="retired"),
                  bridge(rung="unknown"),bridge(rung=[]),bridge(n="trainer"),bridge(r="reep_old"),bridge(x=" "),bridge(x=7)):
            c=self.run_audit([b])
            self.assertEqual(c.get("structurally_unambiguous_keys",0),0)
    def test_invalid_meta(self):
        for m in (M|{"license":"unknown"},M|{"source_as_of":"2027-01-01T00:00:00Z"},
                  M|{"source_as_of":"2026-12-18"},M|{"schema":"unknown"}):
            self.assertEqual(self.run_audit([bridge()],m=m),{"metadata_invalid":1})
        self.assertEqual(self.run_audit(m=M|{"schema":"v0"}),{"frozen_v0_not_supported":1})
if __name__ == "__main__":
    unittest.main()
