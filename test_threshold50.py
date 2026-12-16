import time,unittest
from unittest.mock import patch
import wechat_push as push
import cex_anomalies as cross
import futures_market as futures
from stablecoins import STABLECOINS

class ThresholdPolicy(unittest.TestCase):
    def setUp(self):self.now=time.time()
    def liquid(self,a):return {**a,'push_liquidity_verified':True,'push_pool_liquidity':100000,'push_pool_observed_at':self.now}
    def test_all_stable_spot_rules_retained_and_normal_fifty_boundary(self):
        for token in (*STABLECOINS,'BTC','EVAA'):
            threshold=5 if token in STABLECOINS else 50
            for drop in (4.99,5,25,49.99,50):
                self.assertEqual(push.qualifies({'type':'cex_crash','token':token,'drop_percent':drop,'price':1,'observed_at':self.now}),drop>=threshold,(token,drop))
    def test_dex_thresholds_and_stable_exceptions(self):
        for token in ('BTC','USDT'):
            for gap in (20,25,25.01,49.99,50):
                a=self.liquid({'type':'indicative_spread','token':token,'spread_identity':'verified','indicative_spread_percent':gap})
                self.assertEqual(push.qualifies(a),gap>25 if token=='USDT' else gap>=50)
                a=self.liquid({'type':'multi_pool_price_drop','token':token,'drop_percent':gap})
                self.assertEqual(push.qualifies(a),gap>=25 if token=='USDT' else gap>=50)
    def test_cex_spread_twenty_only_for_stables(self):
        for token in ('EVAA','USDT'):
            threshold=20 if token=='USDT' else 50
            for gap in (19.99,20,25,49.99,50):
                a={'type':'cex_cross_spread','symbol':token,'token':token,'price':2,'observed_at':self.now,
                   'cex_spread_percent':gap,'buy_venue':'Gate','sell_venue':'Bitget','cex_depth_review':{
                   'asset_identity':{'rows':[{'venue':v,'identity_verified':True} for v in ('Gate','Bitget')]},
                   'book_valid_until':self.now+15,'current_reference_spread_percent':gap,
                   'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'5'}]}}
                self.assertEqual(cross.cross_push_check(a,self.now)[0],gap>=threshold)
                self.assertEqual(push.qualifies(a),gap>=threshold)
    def test_futures_crash_fifty_surge_and_stables_unchanged(self):
        for token,kind,threshold in [('EVAA','futures_crash',50),('EVAA','futures_surge',25),('USDT','futures_crash',25)]:
            for change in (24.99,25,49.99,50):
                a={'type':kind,'symbol':token,'market_type':'perpetual','price':1,
                   'observed_at':self.now,'source_timestamp':self.now,
                   'drop_percent' if kind=='futures_crash' else 'rise_percent':change}
                self.assertEqual(futures.qualifies(a,self.now),change>=threshold)
                self.assertEqual(push.qualifies(a),change>=threshold)
        allowed={'EVAAUSDT':'EVAA'}
        def item(price,stamp):return {'s':'EVAAUSDT','c':str(price),'q':'100000','E':stamp*1000}
        for price,expected in ((75,False),(50.01,False),(50,True)):
            detector=futures.Detector();detector.observe(item(100,self.now-5),allowed,self.now-5)
            self.assertEqual(bool(detector.observe(item(price,self.now),allowed,self.now)),expected)

if __name__=='__main__':unittest.main()
