import unittest,time
from unittest.mock import patch
import futures_market as f
import wechat_push as push

class FuturesTests(unittest.TestCase):
    def setUp(self):self.now=time.time();self.allowed={'EVAAUSDT':'EVAA'}
    def item(self,price,stamp,**kw):return dict(s='EVAAUSDT',c=str(price),q='100000',E=stamp*1000,**kw)
    def test_windows_rise_drop_and_cooldown(self):
        for seconds in (5,30,60,300):
            for price,kind in ((125,'futures_surge'),(75,'futures_crash')):
                d=f.Detector();self.assertEqual(d.observe(self.item(100,self.now),self.allowed,self.now),[])
                events=d.observe(self.item(price,self.now+seconds),self.allowed,self.now+seconds)
                self.assertTrue(events);self.assertEqual(events[0]['type'],kind)
                self.assertEqual(events[0]['window_seconds'],seconds)
                self.assertFalse(d.observe(self.item(price,self.now+seconds+1),self.allowed,self.now+seconds+1))
    def test_stale_wrong_market_invalid_and_out_of_order(self):
        d=f.Detector();d.observe(self.item(100,self.now),self.allowed,self.now)
        for item in (self.item(75,self.now+5,st=2),self.item('nan',self.now+5),self.item(75,self.now-20),
                     {**self.item(75,self.now+5),'s':'STOCKUSDT'}, {**self.item(75,self.now+5),'q':'9999'}):
            self.assertEqual(d.observe(item,self.allowed,self.now+5),[])
    def test_bounded_memory(self):
        d=f.Detector()
        for i in range(1500):d.observe(self.item(100,self.now+i),self.allowed,self.now+i)
        self.assertLessEqual(len(d.history['EVAAUSDT']),64)
        d.retain({});self.assertFalse(d.history)
    def test_catalogue_excludes_non_crypto_and_delivery(self):
        base=dict(symbol='EVAAUSDT',baseAsset='EVAA',status='TRADING',quoteAsset='USDT',contractType='PERPETUAL',underlyingType='COIN')
        with patch('asset_filter.excluded',return_value=False):
            result=f.catalogue({'symbols':[base,{**base,'symbol':'EQUSDT','underlyingType':'EQUITY'},
                {**base,'symbol':'NEXTUSDT','contractType':'CURRENT_QUARTER'}, {**base,'symbol':'USDUSDC','quoteAsset':'USDC'}]})
        self.assertEqual(result,self.allowed)
    def test_push_independent_from_funding_and_no_trading(self):
        d=f.Detector();d.observe(self.item(100,self.now-5),self.allowed,self.now-5)
        event=d.observe(self.item(75,self.now),self.allowed,self.now)[0]
        event['funding_review']={'status':'blocked'}
        self.assertTrue(push.qualifies(event))
        with patch.object(push,'send') as send:push.send_market(event)
        self.assertIn('币安合约暴跌',send.call_args.args[0]);self.assertIn('不是杠杆收益',send.call_args.args[1])
        self.assertFalse(push.qualifies({**event,'drop_percent':24.99}))
        self.assertFalse(f.qualifies(event,self.now+91))
        self.assertFalse(f.qualifies({**event,'source_timestamp':self.now-100},self.now))

if __name__=='__main__':unittest.main()
