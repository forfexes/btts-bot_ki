import copy
from collections import Counter
import unittest
from unittest.mock import patch
import os
import netrattler_builder_styles as styles

DAY="2026-12-20"
def rows():
    out=[]
    for player,team,categories in (("Ada","H",("fouls","fouls_won","tackles","shots","sot")),
                                    ("Bea","A",("fouls","fouls_won","tackles","shots","sot")),
                                    ("Clara","A",("shots","sot"))):
        for cat in categories:
            for line in (.5,1.5):
                out.append(dict(player=player,team=team,match="Home vs Away",league="League",
                    category=cat,market=f"{cat} Over {line}",line=line,odds=1.55,model_prob=.78,
                    source="pinnacle",fixture_id="X",home_id="H",away_id="A",player_id=player,
                    player_team_id=team,quote_id=f"{player}-{cat}-{line}",odds_observed=True,
                    quote_observed_at=DAY+"T12:00:00+00:00",kickoff=DAY+"T18:00:00+00:00"))
    return out

def get(sample):
    with patch.dict(os.environ,{"NETRATTLER_BUILDER_STRICT_EDGE":"true",
                                "NETRATTLER_MAX_BUILDERS_PER_MATCH":"30"}):
        return styles.build_builder_picks(sample,match_date=DAY,max_builders=30)

class NateExactTest(unittest.TestCase):
    def test_entry_point_exact_structures(self):
        picks=get(rows())
        m=lambda s:[p for p in picks if p.style==s]
        duel=m("NATE FOUL DUEL")[0]
        self.assertEqual({(l.player_id,l.category) for l in duel.legs},
                         {(p,c) for p in ("Ada","Bea") for c in ("fouls","fouls_won")})
        self.assertEqual(len(m("NATE FOUL TACKLES")[0].legs),2)
        self.assertEqual(len({l.player_id for l in m("NATE SHOT TRIPLET")[0].legs}),3)
        self.assertEqual(len(m("NATE FIXED 2X2")[0].legs),4)
        self.assertTrue(all(Counter(l.line for l in p.legs)[1.5]==1 for p in m("NATE ALT-LINE")))
        self.assertTrue(m("NATE ALT-TOGETHER"))
        self.assertTrue(all(all(l.line==1.5 for l in p.legs) for p in m("NATE ALT-TOGETHER")))
        self.assertNotIn("Nate",styles.public_style(duel.style))

    def test_unverified_alts_and_under_not_promoted(self):
        sample=rows()
        for p in sample:
            if p["line"]==1.5:
                p.pop("quote_id")
            if p["category"]=="tackles":
                p["market"]=p["market"].replace("Over","Under")
        got=get(sample)
        self.assertFalse(any(p.style in {"NATE ALT-LINE","NATE ALT-TOGETHER","NATE FOUL TACKLES"} for p in got))
        self.assertTrue(any(p.style=="NATE FOUL DUEL" for p in got))

    def test_alternate_requires_higher_occurrence_count_not_alias_or_push(self):
        sample=rows()
        for p in sample:
            if p["line"]==1.5:
                p.update(line=1,market=p["category"]+" 1+")
        self.assertFalse(any(p.style in {"NATE ALT-LINE","NATE ALT-TOGETHER"} for p in get(sample)))
        for p in sample:
            if p["line"]==1:
                p["market"]=p["category"]+" Over 1"
        self.assertFalse(any(p.style in {"NATE ALT-LINE","NATE ALT-TOGETHER"} for p in get(sample)))

    def test_no_duel_across_different_verified_fixtures(self):
        sample=rows()
        for p in sample:
            if p["player_team_id"]=="A":
                p["fixture_id"]="different"
        self.assertFalse(any(p.style=="NATE FOUL DUEL" for p in get(sample)))

if __name__=="__main__":
    unittest.main()
