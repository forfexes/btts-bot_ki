import unittest
from unittest.mock import patch
import netrattler_settlement_v16_final as s


class ObservedPlayerStat(unittest.TestCase):
    def setUp(self):
        self.leg = {'player': 'Test Player', 'date': '2026-12-12', 'category': 'fouls', 'line': 1}
        self.row = {'player_name': 'Test Player', 'date': '2026-12-12', 'minutes': 90}

    def state(self, stat, category='fouls'):
        with patch.object(s, 'find_player_stat', side_effect=lambda leg, rows: next(iter(rows), None)):
            return s.settle_player_market(dict(self.leg, category=category), [dict(self.row, **stat)], None)[0]

    def test_missing_is_not_a_measured_zero(self):
        for bad in (None, '', 'unknown', 'NaN', -1, 1.5, True):
            with self.subTest(bad=bad):
                self.assertEqual(self.state({'fouls': bad}), 'pending')
                tall = dict(self.row, stat_name='fouls', stat_value=bad)
                self.assertEqual(self.state(s._aggregate_player_rows([tall])[0]), 'pending')
        self.assertEqual(self.state({}), 'pending')
        self.assertEqual(self.state({'fouls': 0}), 'loss')
        self.assertEqual(self.state({'stat_name': 'fouls', 'stat_value': '0'}), 'loss')
        self.assertEqual(self.state({'fouls': 2}), 'win')

    def test_dont_mix_tackles_won_or_generic_bookings(self):
        for row in ({'tackles_won': 2}, {'stat_name': 'tackles_won', 'stat_value': 2}):
            self.assertEqual(self.state(row,'tackles_committed'), 'pending')
        self.assertEqual(self.state({'tackles_committed': 0},'tackles_committed'), 'loss')
        self.assertEqual(self.state({'cards': 1},'yellow_cards'), 'pending')
        self.assertEqual(self.state({'yellow_cards': 1},'booked'), 'pending')
        self.assertEqual(self.state({'yellow_cards': 0},'yellow_cards'), 'loss')

    def test_explicit_category_does_not_override_generic_booking(self):
        with patch.object(s, 'find_player_stat', side_effect=lambda leg, rows: next(iter(rows), None)):
            for market in ('Player To Be Booked', 'Player To Be Carded', 'Player to receive a card', 'to_receive_card'):
                leg = dict(self.leg, category='yellow_cards', market=market)
                self.assertEqual(s.settle_player_market(leg, [dict(self.row, yellow_cards=1)], None)[0], 'pending')
            for market in ('Player to receive a yellow card', 'yellow_cards', 'Yellow cards over 0.5'):
                leg = dict(self.leg, category='yellow_cards', market=market)
                self.assertEqual(s.settle_player_market(leg, [dict(self.row, yellow_cards=1)], None)[0], 'win')

    def test_void_only_through_separate_existing_review(self):
        reviewed = dict(self.leg, player='Giovanni Reyna', match='USA vs Haiti', date='2026-11-17', team='USA')
        self.assertEqual(s.settle_player_market(reviewed, [], None)[0], 'void')
        self.assertEqual(s.settle_player_market(dict(reviewed, player='Another Player'), [], None)[0], 'pending')
        self.assertEqual(self.state({'minutes': 0, 'fouls': 0}), 'pending')


if __name__ == '__main__':
    unittest.main()
