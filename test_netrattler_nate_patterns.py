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
                    category=cat,market=f"{cat} Over {line}",line=line,odds=1.60,model_prob=.78,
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

    def test_verified_5_6_nested_roster_and_distinct_threshold_variants(self):
        sample=[p for p in rows() if p["category"]=="shots"]
        for name,team in (("Dee","H"),("Ella","A"),("Fia","H")):
            for item in (p for p in sample if p["player"]=="Ada"):
                sample.append(dict(item,player=name,player_id=name,team=team,player_team_id=team,
                                   quote_id=f"{name}-{item['line']}"))
        picks={p.style:p for p in get(sample)}
        five=picks["NATE SIZE FIVE"]
        six=picks["NATE SIZE SIX"]
        self.assertEqual(six.legs[:5],five.legs)
        self.assertEqual(len({l.player_id for l in six.legs}),6)
        for size,low in ((5,five),(6,six)):
            one=picks[f"NATE ALT-LINE {size}L"]
            all_raised=picks[f"NATE ALT-TOGETHER {size}L"]
            for new,expected in ((one,1),(all_raised,size)):
                self.assertEqual([(l.player_id,l.fixture_id,l.category) for l in low.legs],
                                 [(l.player_id,l.fixture_id,l.category) for l in new.legs])
                self.assertEqual(sum(b.line>a.line for a,b in zip(low.legs,new.legs)),expected)
        example=next(x for x in sample if x["player"]=="Fia" and x["line"]==.5)
        example.pop("quote_id")
        for p in sample:
            if p["player"]=="Fia":
                p.pop("quote_id",None)
        self.assertFalse(any(p.style.endswith("SIX") for p in get(sample)))

    def test_no_duel_across_different_verified_fixtures(self):
        sample=rows()
        for p in sample:
            if p["player_team_id"]=="A":
                p["fixture_id"]="different"
        self.assertFalse(any(p.style=="NATE FOUL DUEL" for p in get(sample)))

if __name__=="__main__":
    unittest.main()
