import time,unittest
from unittest.mock import patch
import asset_filter as a
import cex_market as c
import wechat_push as p

class LeveragedChecks(unittest.TestCase):
    def setUp(self):self.saved=set(a.GATE_LEVERAGED)
    def tearDown(self):a.GATE_LEVERAGED.clear();a.GATE_LEVERAGED.update(self.saved)
    def row(self,symbol,price='1',**kw):
        return {'currency_pair':symbol+'_USDT','last':price,'quote_volume':'100000',
                'highest_bid':price,'lowest_ask':price,**kw}
    def norm(self,rows):
        with patch('cex_market.pathlib.Path.exists',return_value=False):return c.normalize('Gate',rows,time.time())
    def test_reported_etfs_removed_from_samples_and_push_queue(self):
        for symbol in ('ICP3L','FIL3L','BNB5L'):
            self.assertTrue(a.excluded({'venue':'Gate','symbol':symbol}))
            for price in ('670.02','0.66366'):
                self.assertFalse(self.norm([self.row(symbol,price)]))
            alert={'type':'cex_crash','venue':'Gate','chain':'Gate','token':symbol,'pair':symbol+'_USDT',
                   'drop_percent':99.9,'price':.66,'observed_at':time.time()}
            self.assertFalse(p.qualifies(alert))
            with patch.object(p,'send') as send:p.send_market(alert);send.assert_not_called()
    def test_new_etf_metadata_blocks_even_if_missing_from_catalogue(self):
        a.GATE_LEVERAGED.discard('NEW5S')
        self.assertFalse(self.norm([self.row('NEW5S',etf_net_value='.5',etf_leverage='-5')]))
        self.assertTrue(a.excluded({'venue':'Gate','symbol':'NEW5S'}))
    def test_underlying_coins_and_real_crashes_remain_eligible(self):
        for symbol in ('ICP','FIL','BNB'):
            self.assertFalse(a.excluded({'venue':'Gate','symbol':symbol}))
            self.assertEqual(len(self.norm([self.row(symbol)])),1)
            self.assertTrue(p.qualifies({'type':'cex_crash','venue':'Gate','token':symbol,
                'drop_percent':99.9,'price':.001,'observed_at':time.time()}))
    def test_suffix_does_not_blindly_exclude_unrelated_assets(self):
        self.assertFalse(a.excluded({'venue':'Gate','symbol':'REAL3L'}))
        self.assertFalse(a.excluded({'venue':'Other','symbol':'ICP3L'}))
        self.assertEqual(len(self.norm([self.row('REAL3L')])),1)

if __name__=='__main__':unittest.main()
