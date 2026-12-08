from unittest.mock import patch, Mock
from pathlib import Path
import unittest
import os,sys
def check(scr,sync):
    mocks = [(scr, "scraper"), (sync, "sync")]
    for m,name in mocks:
      for ok in [True,False]:
       post = Mock(return_value=Mock(ok=ok,status_code=200 if ok else 402,text=''))
       post.return_value.json.return_value={'code':'53100'} if not ok else []
       with patch.object(m['requests'],'post',post), patch.object(m['requests'],'delete') as delete:
        if name=='scraper':
         m.update(PLAYERS_DB_URL='https://example.invalid',PLAYERS_DB_KEY='fake')
         m['_long_to_wide']=Mock(return_value=[{'player_key':'p','event_id':'fresh'}])
         m['scrape_player_stats']=lambda day: m['write_player_game_log']([{}])
         m['send_telegram']=Mock()
         with patch.object(sys,'argv',['scrape_player_stats.py','--stats-only','--date','2026-12-07']): m['main']()
        else:
         m.update(SB='https://example.invalid',SK='fake')
         m['fetch_all']=Mock(return_value=[{}])
         m['build_canonical']=Mock(return_value=[{'player_key':'p','event_id':'fresh'}]*1001)
         m['trim_rows']=lambda records,*x:records
         m['fetch_existing_keys']=Mock(return_value=[('old','old')])
         m['plan_writes']=Mock(return_value=([{'player_key':'p','event_id':'fresh'}],['old']))
         with patch.dict(os.environ,{'GAME_LOG_PRUNE_OLD':'1'}):
          assert m['main']()==(0 if ok else 75)
        assert post.call_count==(2 if name=='scraper' and not ok else 1),post.call_args_list
        assert all('/rest/v1/player_game_log' in c.args[0] and '/rpc/' not in c.args[0] for c in post.call_args_list)
        delete.assert_not_called()

def load(s):
    d = {'__name__': 'candidate'}
    exec(compile(s, 'candidate.py', 'exec'), d)
    return d


class NoAutomaticHistoryPrune(unittest.TestCase):
    def test_scraper_and_sync_never_prune_on_success_or_capacity_failure(self):
        root = Path(__file__).parent
        check(load((root / 'scrape_player_stats.py').read_text()),
              load((root / 'netrattler_game_log_sync.py').read_text()))


if __name__ == '__main__':
    unittest.main()
