import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch
import netrattler_game_log_sync as sync

class SyncTests(unittest.TestCase):
    def setUp(self):
        d=datetime.now(timezone.utc).date().isoformat()
        self.row=dict(player_key='player', event_id=d+':player', match_date=d,
                      player_id='11', team='Team', league='L', source='espn', sot=1, tackles=3)
    @patch.object(sync.requests,'post')
    def test_capacity_bails_at_first_rejected_batch_without_retry(self,post):
        post.side_effect=[Mock(ok=True), Mock(ok=False,status_code=503,json=lambda:{'code':'53100'})]
        self.assertEqual(sync.sync_update([self.row]*1700),(800,75))
        self.assertEqual(post.call_count,2)
    @patch.object(sync.requests,'post')
    def test_other_failures_have_nonzero_exit(self,post):
        post.return_value=Mock(ok=False,status_code=403,json=lambda:{'code':'42501'})
        self.assertEqual(sync.sync_update([self.row]*1600),(0,1))
        self.assertEqual(post.call_count,1)
    @patch.object(sync.requests,'delete')
    @patch.object(sync.requests,'post')
    def test_real_main_never_prunes_on_failed_write(self,post,delete):
        post.return_value=Mock(ok=False,status_code=503,json=lambda:{'code':'53100'})
        rows=[dict(self.row, event_id=f'id{i}') for i in range(1001)]
        with patch.multiple(sync,SB='https://example.invalid',SK='mock',fetch_all=Mock(return_value=[]),
                            build_canonical=Mock(return_value=[]),trim_rows=Mock(return_value=rows),
                            fetch_existing_keys=Mock(return_value={}),fetch_recent_values=Mock(return_value={})):
            self.assertEqual(sync.main(),75)
        delete.assert_not_called()
    @patch.object(sync.requests,'post')
    @patch.object(sync.requests,'delete')
    def test_invalid_inventory_refuses_mutations(self,delete,post):
        with patch.multiple(sync,SB='https://example.invalid',SK='mock',fetch_all=Mock(return_value=[]),
                            build_canonical=Mock(return_value=[]),trim_rows=Mock(return_value=[self.row]),
                            fetch_existing_keys=Mock(return_value=None)):
            self.assertEqual(sync.main(),1)
        post.assert_not_called()
        delete.assert_not_called()

if __name__=='__main__':
    unittest.main()
