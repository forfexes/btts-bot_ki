import unittest
from netrattler_keyless_history_smoke import parse

class TestFreeHistory(unittest.TestCase):
    def test_openfootball_dedup_and_ignore_unplayed(self):
        match={"date":"2025-09-01","team1":"A","team2":"B","score":{"ft":[2,1]}}
        self.assertEqual(parse("openfootball",{"matches":[match,match,{"date":"2025-09-02","team1":"C","team2":"D"}]}),1)
    def test_openfootball_array_score(self):
        matches=[{"date":"2025-08-16","team1":"A","team2":"B","score":[0,0]},
                 {"date":"2025-08-17","team1":"C","team2":"D","score":{"ht":[0,0]}},
                 {"date":"2025-08-18","team1":"E","team2":"F","score":"postponed"}]
        self.assertEqual(parse("openfootball",{"matches":matches}),1)
    def test_conflict(self):
        match={"date":"2025-09-01","team1":"A","team2":"B","score":{"ft":[2,1]}}
        with self.assertRaises(ValueError): parse("openfootball",{"matches":[match,{**match,"score":{"ft":[0,1]}}]})
    def test_final_not_half_time(self):
        match={"matchID":1,"matchIsFinished":True,"matchResults":[{"resultTypeID":1,"pointsTeam1":0,"pointsTeam2":0},{"resultTypeID":2,"pointsTeam1":1,"pointsTeam2":0}]}
        self.assertEqual(parse("openligadb",[match,match,{**match,"matchID":2,"matchIsFinished":False}]),1)
    def test_catalog_dedup(self):
        x={"competition_id":1,"season_id":2}
        self.assertEqual(parse("statsbomb_catalog",[x,x,{"competition_id":1}]),1)
if __name__=="__main__": unittest.main()
