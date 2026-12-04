import time,unittest
from unittest.mock import patch
import alpha_market as a
import cex_anomalies as c
import wechat_push as push

class AlphaTests(unittest.TestCase):
    def setUp(self):
        self.now=time.time();self.ca='0x'+'1'*40
        self.t={'symbol':'EVAA','name':'EVAA','alphaId':'ALPHA_409','chainId':'56',
                'contractAddress':self.ca,'offline':False,'stockState':False,'price':'5',
                'volume24h':'100000','canTransfer':False}
        self.old_tokens=dict(a.TOKENS);self.old_state=dict(a.STATE)
        a.TOKENS.clear();a.TOKENS.update(a.catalogue([self.t]));a.STATE['updated']=self.now
    def tearDown(self):
        a.TOKENS.clear();a.TOKENS.update(self.old_tokens);a.STATE.clear();a.STATE.update(self.old_state)
    def test_catalogue_rejects_conflicting_symbols_and_stocks(self):
        self.assertIn('EVAA',a.catalogue([self.t]))
        for change in ({'offline':True},{'stockState':True},{'offsell':True},{'denomination':1000},{'chainId':'999'},{'contractAddress':'fake'},
                       {'price':'NaN'},{'volume24h':'10'},{'alphaId':'../bad'}):
            self.assertFalse(a.catalogue([{**self.t,**change}]))
        self.assertFalse(a.catalogue([self.t,{**self.t,'contractAddress':'0x'+'2'*40}]))
    def test_only_fresh_spot_rows_become_candidates(self):
        r={'venue':'Gate','symbol':'EVAA','quote_symbol':'USDT','price':2,'volume_h24':10000,'observed_at':self.now}
        self.assertIn('EVAA',a.candidates(a.TOKENS,[r],self.now))
        for change in ({'price':4.9},{'observed_at':self.now-46},{'stale':True},{'venue':'Binance Futures'},{'quote_symbol':'USDC'}):
            self.assertFalse(a.candidates(a.TOKENS,[{**r,**change}],self.now))
    def test_alpha_book_identity_time_order_and_precision(self):
        d={'symbol':'ALPHA_409USDT','T':self.now*1000,'bids':[['0.00000001','100']],
           'asks':[['0.00000002','100']]}
        def load(data):
            with patch.object(a.cex_review,'fetch',return_value={'code':'000000','data':data}):return a.book('EVAA')
        self.assertEqual(load(d)['bids'][0][0],'0.00000001')
        for change in ({'T':(self.now-16)*1000},{'symbol':'ALPHA_1USDT'},
                       {'bids':[['3','1']],'asks':[['2','1']]},{'asks':[]},
                       {'bids':[['1','1'],['2','1']]},{'bids':[['NaN','1']]}):
            with self.assertRaises(ValueError):load({**d,**change})
    def test_evaa_150_percent_both_directions_and_closed_outbound(self):
        row={'venue':a.VENUE,'symbol':'EVAA','pair':'ALPHA_409USDT','quote_symbol':'USDT',
             'bid':5,'ask':5.01,'price':5,'volume_h24':10000,'observed_at':self.now,'contract':self.ca,'alpha_chain':'bsc'}
        peer={**row,'venue':'Gate','pair':'EVAA_USDT','bid':1.99,'ask':2,'price':2}
        event=c.cross_signal(row,[peer],self.now)
        self.assertEqual(event['buy_venue'],'Gate');self.assertEqual(event['sell_venue'],a.VENUE)
        self.assertEqual(event['cex_spread_percent'],150)
        net=[{'name':'BSC','ca':self.ca,'deposit':True,'withdraw':True,'project_name':'EVAA'}]
        def networks(v,s):return a.networks(s) if v==a.VENUE else net
        with patch.object(c.cex_review,'networks',side_effect=networks):identity=c.identity_review({a.VENUE,'Gate'},'EVAA')
        self.assertTrue(identity['all_confirmed'])
        event['cex_depth_review']={'asset_identity':identity,'book_valid_until':self.now+10,
            'current_reference_spread_percent':150,'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'70'}]}
        self.assertTrue(c.cross_push_check(event,self.now)[0]);self.assertTrue(push.qualifies(event))
        self.assertFalse(c.cross_push_check({**event,'contract':'0x'+'9'*40},self.now)[0])
        reverse={**event,'buy_venue':a.VENUE,'sell_venue':'Gate'}
        self.assertFalse(c.cross_push_check(reverse,self.now)[0])
        a.TOKENS['EVAA']['canTransfer']=True
        self.assertIsNone(a.networks('EVAA')[0]['withdraw'])
        identity['rows'][0]['identity_verified']=False
        self.assertFalse(c.cross_push_check(event,self.now)[0])
    def test_no_mismatched_contract_or_stale_directory(self):
        with patch.object(c.cex_review,'networks',side_effect=lambda v,s:a.networks(s) if v==a.VENUE else
                          [{'name':'BSC','ca':'0x'+'2'*40,'project_name':'EVAA'}]):
            identity=c.identity_review({a.VENUE,'Gate'},'EVAA')
        self.assertTrue(identity['contract_conflict']);self.assertFalse(identity['all_confirmed'])
        a.STATE['updated']=self.now-80
        with self.assertRaises(ValueError):a.networks('EVAA')

if __name__=='__main__':unittest.main()
