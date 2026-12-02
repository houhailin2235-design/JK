import time,unittest
from decimal import Decimal
from unittest.mock import patch
import cex_anomalies as a
import cex_market as m
import cex_review as c
import wechat_push as push

class AnomalyChecks(unittest.TestCase):
    def setUp(self):
        self.now=time.time()
        self.row={'key':'Bitget:OPUSDT','venue':'Bitget','symbol':'OP','pair':'OPUSDT','price':1.,
                  'bid':.99,'ask':1.,'volume_h24':100000,'observed_at':self.now,'quote_symbol':'USDT','stale':False}
    def test_bitget_normalization_and_stocks_closed_by_catalog(self):
        data={'code':'00000','data':[{'symbol':'OPUSDT','category':'SPOT','ts':str(self.now*1000),
              'lastPrice':'1.3','bid1Price':'1.29','ask1Price':'1.31','turnover24h':'20000'},
              {'symbol':'STOCKUSDT','lastPrice':'2','ts':str(self.now*1000)}]}
        with patch.object(m,'BITGET_ACTIVE',{'OPUSDT'}):
            rows=m.normalize('Bitget',data,self.now)
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['ask'],1.31)
        with patch.object(m,'BITGET_ACTIVE',None):self.assertEqual(m.normalize('Bitget',data,self.now),[])
    def test_no_kucoin_runtime_entry(self):
        self.assertNotIn('KuCoin',m.URLS);self.assertNotIn('KuCoin',c.VENUES)
        with patch.object(c,'fetch') as fetch:
            for method in (c.networks,c.market,c.book):
                with self.assertRaises(ValueError):method('KuCoin','OP')
            fetch.assert_not_called()
        self.assertFalse(push.qualifies({**self.row,'venue':'KuCoin','type':'cex_crash','drop_percent':40}))
    def test_surge_all_retained_venues_and_windows(self):
        for venue in ('Binance','OKX','Gate','Bitget'):
            for seconds in (5,30,60):
                d=a.RiseDetector()
                row={**self.row,'venue':venue,'key':venue+':OPUSDT'}
                self.assertFalse(d.observe(row,self.now))
                events=d.observe({**row,'price':1.25},self.now+seconds)
                self.assertEqual(events[0]['rise_percent'],25)
                self.assertEqual(events[0]['window_seconds'],seconds)
                self.assertFalse(d.observe({**row,'price':1.5},self.now+seconds+1))
    def test_cross_uses_bid_ask_not_last_or_high(self):
        peer={**self.row,'venue':'Gate','pair':'OP_USDT','bid':1.6,'ask':1.61,'price':19}
        result=a.cross_signal(self.row,[peer],self.now)
        self.assertEqual(result['buy_venue'],'Bitget');self.assertEqual(result['sell_venue'],'Gate')
        self.assertEqual(result['cex_spread_percent'],60)
        self.assertIsNone(a.cross_signal(self.row,[{**peer,'bid':1.1999,'ask':1.21}],self.now))
        self.assertEqual(a.cross_signal(self.row,[{**peer,'bid':1.2001,'ask':1.21}],self.now)['cex_spread_percent'],20.01)
        self.assertIsNone(a.cross_signal(self.row,[{**peer,'bid':1.01,'ask':1.02}],self.now))
    def test_stale_quote_or_wrong_quote_and_inverted_rejected(self):
        peer={**self.row,'venue':'Gate','bid':1.6,'ask':1.61}
        for change in ({'stale':True},{'observed_at':self.now-46},{'quote_symbol':'USDC'},{'inverted':True},{'bid':float('nan')},{'ask':1.0}):
            self.assertIsNone(a.cross_signal(self.row,[{**peer,**change}],self.now))
    def test_thresholds_expiry_and_message(self):
        event={**self.row,'type':'cex_surge','rise_percent':25,'token':'OP'}
        self.assertTrue(push.qualifies(event))
        self.assertFalse(push.qualifies({**event,'rise_percent':24.99}))
        self.assertFalse(push.qualifies({**event,'observed_at':self.now-91}))
        with patch.object(push,'send') as send:push.send_market({**event,'cex_depth_review':{'high_bid_still_present':False}})
        self.assertIn('短时拉升 25.00%',send.call_args.args[0])
        self.assertIn('已回落',send.call_args.args[1]);self.assertIn('不代表可套利',send.call_args.args[1])
    def test_buy_asks_weighted_not_top_price(self):
        quantity,left=a.buy_depth([['1','10'],['2','100']],Decimal(50))
        self.assertEqual(quantity,30);self.assertEqual(left,0)
        quantity,left=a.buy_depth([['1','10']],Decimal(50))
        self.assertEqual(quantity,10);self.assertEqual(left,40)
    def test_depth_review_partial_and_disappeared_gap(self):
        event={**self.row,'type':'cex_cross_spread','buy_venue':'Binance','sell_venue':'Bitget'}
        def books(venue,symbol):
            return {'bids':[['0.9','1000']],'asks':[['1','1000']],'valid_until':self.now+15}
        with patch.object(c,'book',side_effect=books),patch.object(a,'identity_review',return_value={'rows':[],'all_confirmed':False}):
            review=a.depth_review(event)
        self.assertLess(review['current_reference_spread_percent'],25)
        self.assertFalse(review['executable'])
        self.assertEqual(len(review['amounts']),2)
        self.assertTrue(all(Decimal(x['book_net_before_transfer_usdt'])<0 for x in review['amounts']))
        with patch.object(c,'book',return_value={'bids':[['2','1']],'asks':[['1','1']],'valid_until':self.now+15}),patch.object(a,'identity_review',return_value={'rows':[],'all_confirmed':False}):
            review=a.depth_review(event)
        self.assertTrue(all(x['book_net_before_transfer_usdt'] is None for x in review['amounts']))
    def test_identity_requires_same_chain_and_complete_ca(self):
        ca='0x'+'1'*40
        for other,confirmed in (({'name':'ERC20','ca':ca.upper().replace('0X','0x')},True),
                                ({'name':'BSC','ca':ca},False),
                                ({'name':'ETH','ca':'1'*6},False),
                                ({'name':'ETH','ca':'0x'+'2'*40},False),
                                ({'name':'unknown','ca':ca},False)):
            with patch.object(c,'networks',side_effect=lambda v,s:[{'name':'ETH','ca':ca}] if v=='Gate' else [other]),patch.object(c,'market',return_value={}):
                result=a.identity_review({'Gate','Bitget'},'TOKEN')
            self.assertEqual(result['all_confirmed'],confirmed)
            self.assertTrue(all(r['identity_verified']==confirmed for r in result['rows']))
    def test_identity_missing_credentials_never_confirms(self):
        with patch.object(c,'networks',side_effect=ValueError('private error')),patch.object(c,'market',return_value={}):
            result=a.identity_review({'Binance','Gate'},'ACE')
        self.assertFalse(result['all_confirmed']);self.assertEqual(len(result['rows']),2)
        self.assertNotIn('private error',str(result))
    def test_abbreviation_uses_ordered_original_letters(self):
        for left,right,matched in [('Fsnst','Fusionist',True),('ABMC','ABC',False),('ABC','CBA',False),('Fusionist M','Fusionist',False),('Token2','Token3',False)]:
            self.assertEqual(a.abbreviated_name_matches(left,right),matched)
        self.assertTrue(a.abbreviated_name_matches('Fusionist','FUSION-IST'))
        self.assertTrue(a.abbreviated_name_matches('OP','Optimism'))
        self.assertFalse(a.abbreviated_name_matches('EDGE','EDGE','EDGE'))
        self.assertFalse(a.abbreviated_name_matches('项目A','其他项目A'))
        with patch.object(a,'project_catalogue',return_value={'ACE':['Fusionist'],'EDGE':['Edge','edgeX']}):
            self.assertEqual(a.match_project_names(['Fusionist','Fsnst'],'ACE'),(True,'Fusionist'))
            self.assertFalse(a.match_project_names(['Fusionist','Fusionist M'],'ACE')[0])
            self.assertFalse(a.match_project_names(['Edge','edgeX'],'EDGE')[0])
            self.assertFalse(a.match_project_names(['ABC','ABMC'],'UNKNOWN')[0])
    def test_name_candidate_does_not_confirm_ca_or_override_conflict(self):
        def items(venue,symbol):
            return [{'name':'ETH','ca':'0x'+('1' if venue=='Gate' else '2')*40,
                     'project_name':'Fusionist' if venue=='Gate' else 'Fsnst'}]
        with patch.object(c,'networks',side_effect=items):result=a.identity_review({'Gate','Bitget'},'ACE')
        self.assertTrue(result['name_match']);self.assertTrue(result['contract_conflict'])
        self.assertFalse(result['all_confirmed'])
        self.assertTrue(all(not row['identity_verified'] for row in result['rows']))
        with patch.object(c,'networks',return_value=[]),patch.object(c,'market',return_value={'full_name':'Fusionist'}):
            result=a.identity_review({'Gate','Bitget'},'ACE')
        self.assertTrue(result['name_match']);self.assertFalse(result['contract_conflict'])
        self.assertFalse(result['all_confirmed'])
    def test_name_matched_candidate_push_is_distinct_and_bounded_by_depth(self):
        identity={'name_match':True,'contract_conflict':False,'rows':[{'venue':v,'identity_verified':False,'project_name':n}
                  for v,n in [('Gate','Fusionist'),('Bitget','Fsnst')]]}
        event={**self.row,'type':'cex_cross_spread','cex_spread_percent':60,'buy_venue':'Gate','sell_venue':'Bitget',
               'token':'ACE','cex_depth_review':{'asset_identity':identity,'book_valid_until':self.now+15,
                'current_reference_spread_percent':60,'amounts':[{'input_usdt':50,'full_depth':True,'book_net_before_transfer_usdt':'4'}]}}
        self.assertTrue(push.qualifies(event))
        with patch.object(push,'send') as send:push.send_market(event)
        self.assertIn('名称匹配候选',send.call_args.args[0]);self.assertIn('CA未确认',send.call_args.args[1])
        identity['contract_conflict']=True
        self.assertFalse(push.qualifies(event))
    def test_missing_metadata_push_does_not_override_conflicts_or_price_depth(self):
        identity={'details_missing':True,'name_conflict':False,'contract_conflict':False,
                  'rows':[{'venue':v,'identity_verified':False,'project_name':''} for v in ('Binance','Bitget')]}
        event={**self.row,'type':'cex_cross_spread','cex_spread_percent':60,'buy_venue':'Binance','sell_venue':'Bitget',
               'token':'ACE','cex_depth_review':{'asset_identity':identity,'book_valid_until':self.now+15,
                'current_reference_spread_percent':60,'amounts':[{'input_usdt':50,'full_depth':True,'book_net_before_transfer_usdt':'4'}]}}
        self.assertTrue(push.qualifies(event))
        with patch.object(push,'send') as send:push.send_market(event)
        self.assertIn('身份待核实候选',send.call_args.args[0]);self.assertIn('未确认同一资产',send.call_args.args[1])
        for field in ('name_conflict','contract_conflict'):
            identity[field]=True;self.assertFalse(push.qualifies(event));identity[field]=False
        event['cex_depth_review']['current_reference_spread_percent']=19.99
        self.assertFalse(push.qualifies(event))
    def test_missing_data_and_known_name_conflict_are_separate(self):
        with patch.object(c,'networks',side_effect=ValueError('missing')),patch.object(c,'market',return_value={}):
            result=a.identity_review({'Gate','Bitget'},'UNKNOWN')
        self.assertTrue(result['details_missing']);self.assertFalse(result['name_conflict'])
        with patch.object(c,'networks',return_value=[]),patch.object(a,'project_name',side_effect=lambda v,s,n:'Definitive' if v=='Gate' else 'edgeX'):
            result=a.identity_review({'Gate','Bitget'},'EDGE')
        self.assertTrue(result['details_missing']);self.assertTrue(result['name_conflict'])
    def test_official_okx_name_fallback_without_private_api(self):
        with patch.object(c,'networks',side_effect=ValueError('missing')),patch.object(c,'market',return_value={}):
            result=a.identity_review({'Gate','OKX'},'EDGE')
        self.assertEqual({row['venue']:row['project_name'] for row in result['rows']},{'Gate':'Definitive','OKX':'edgeX'})
        self.assertTrue(result['known_project_conflict']);self.assertTrue(result['name_conflict'])
        self.assertFalse(result['all_confirmed'])
        self.assertTrue(all(row['project_reference']['source'].startswith('https://') for row in result['rows']))
    def test_known_conflict_blocks_scan_and_old_queued_missing_candidate(self):
        row={**self.row,'symbol':'EDGE'}
        for venue in ('Bitget','OKX'):
            peer={**row,'venue':'Gate','bid':3.,'ask':3.1}
            self.assertIsNone(a.cross_signal({**row,'venue':venue},[peer],self.now))
            event={**row,'type':'cex_cross_spread','cex_spread_percent':229,'buy_venue':'Gate','sell_venue':venue,
                'cex_depth_review':{'asset_identity':{'details_missing':True,'name_conflict':False,'contract_conflict':False,
                    'rows':[{'venue':v,'identity_verified':False} for v in ('Gate',venue)]},
                    'book_valid_until':self.now+15,'current_reference_spread_percent':229,
                    'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'100'}]}}
            self.assertFalse(push.qualifies(event))
            with patch.object(push,'send') as send:push.send_market(event)
            send.assert_not_called()
        self.assertFalse(a.known_project_conflict('EDGE',('Bitget','OKX')))
    def test_known_dex_project_conflict_also_blocks_extreme_warning_path(self):
        event={'type':'extreme_spread','token':'EDGE','chain':'base','contract':'0xed6e000def95780fb89734c07ee2ce9f6dcaf110',
               'best_venue':'OKX','indicative_spread_percent':500,'push_liquidity_verified':True,
               'push_pool_liquidity':100000,'push_pool_observed_at':self.now}
        self.assertTrue(a.known_dex_project_conflict(event));self.assertFalse(push.qualifies(event))
        self.assertFalse(a.known_dex_project_conflict({**event,'best_venue':'Gate'}))
        event.update(chain='ethereum',contract='0xb0076de78dc50581770bba1d211ddc0ad4f2a241',best_venue='Gate')
        self.assertTrue(a.known_dex_project_conflict(event));self.assertFalse(push.qualifies(event))
    def test_funding_direction_requires_buy_withdraw_and_sell_deposit(self):
        ca='0x'+'1'*40
        def identity(buy_withdraw=True,sell_deposit=True,other_ca=ca):
            return {'rows':[{'venue':'Gate','funding_networks':a.funding_networks([{'name':'ETH','ca':ca,'withdraw':buy_withdraw,'deposit':False}])},
                            {'venue':'Bitget','funding_networks':a.funding_networks([{'name':'ERC20','ca':other_ca,'withdraw':False,'deposit':sell_deposit}])}]}
        self.assertEqual(a.funding_review(identity(),'Gate','Bitget')['status'],'open')
        self.assertEqual(a.funding_review(identity(False),'Gate','Bitget')['status'],'blocked')
        self.assertEqual(a.funding_review(identity(True,False),'Gate','Bitget')['status'],'blocked')
        self.assertEqual(a.funding_review(identity(None),'Gate','Bitget')['status'],'unknown')
        self.assertEqual(a.funding_review(identity(other_ca='0x'+'2'*40),'Gate','Bitget')['status'],'unknown')
        self.assertEqual(a.funding_review(identity(),'Bitget','Gate')['status'],'blocked')
    def test_funding_unknown_and_delayed_never_claim_normal(self):
        self.assertEqual(c.bool_status('true'),True);self.assertIsNone(c.bool_status(None));self.assertIsNone(c.bool_status(1))
        self.assertIsNone(c.enabled_from_disabled(False,None));self.assertFalse(c.enabled_from_disabled(True,None))
        self.assertTrue(c.enabled_from_disabled(False,False))
        ca='0x'+'1'*40
        items=[{'name':'BSC','ca':ca,'withdraw':True,'withdraw_delayed':True,'deposit':True}]
        networks=a.funding_networks(items)
        self.assertIn('延迟',networks[0]['summary'])
        identity={'rows':[{'venue':v,'funding_networks':networks} for v in ('Gate','Bitget')]}
        self.assertEqual(a.funding_review(identity,'Gate','Bitget')['status'],'unknown')
    def test_closed_required_funding_blocks_push_even_when_identity_missing(self):
        rows=[{'venue':v,'identity_verified':False,'funding_networks':[]} for v in ('Binance','Bitget')]
        event={**self.row,'type':'cex_cross_spread','cex_spread_percent':60,'buy_venue':'Binance','sell_venue':'Bitget',
               'cex_depth_review':{'asset_identity':{'rows':rows,'details_missing':True,'name_conflict':False,'contract_conflict':False},
                                  'book_valid_until':self.now+15,'current_reference_spread_percent':60,
                                  'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'4'}]}}
        self.assertTrue(push.qualifies(event))
        # No full CA is available; the known closed necessary leg must still block.
        rows[1]['funding_networks']=[{'network':'BSC','deposit':False,'withdraw':True}]
        self.assertFalse(push.qualifies(event))
        with patch.object(push,'send') as send:push.send_market(event)
        send.assert_not_called()
        rows[1]['funding_networks'][0]['deposit']=None
        self.assertTrue(push.qualifies(event))
        rows[0]['funding_networks']=[{'network':'ETH','withdraw':False,'deposit':True}]
        self.assertFalse(push.qualifies(event))
        rows[0]['funding_networks'].append({'network':'BSC','withdraw':None})
        self.assertTrue(push.qualifies(event))
    def test_cross_push_requires_identity_live_gap_and_full_amount(self):
        event={**self.row,'type':'cex_cross_spread','cex_spread_percent':60,
               'buy_venue':'Gate','sell_venue':'Bitget','cex_depth_review':{
                   'asset_identity':{'rows':[{'venue':v,'identity_verified':True} for v in ('Gate','Bitget')]},
                   'book_valid_until':self.now+15,'current_reference_spread_percent':60,
                   'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'4'}]}}
        self.assertTrue(a.cross_push_check(event,self.now)[0]);self.assertTrue(push.qualifies(event))
        for change in ({'asset_identity':{'rows':[{'venue':'Gate','identity_verified':True}]}},
                       {'book_valid_until':self.now-1},{'current_reference_spread_percent':19.99},
                       {'amounts':[{'full_depth':False,'book_net_before_transfer_usdt':'700'}]},
                       {'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'NaN'}]},
                       {'amounts':[{'full_depth':True,'book_net_before_transfer_usdt':'-1'}]}):
            failed={**event,'cex_depth_review':{**event['cex_depth_review'],**change}}
            self.assertFalse(a.cross_push_check(failed,self.now)[0]);self.assertFalse(push.qualifies(failed))
    def test_pending_retries_bounded_and_do_not_blacklist_token(self):
        engine=a.Engine(lambda e:None,lambda symbol:[])
        event={**self.row,'type':'cex_cross_spread','cex_spread_percent':60}
        engine.schedule_retry(event)
        due,seq,retry=engine.retries.get_nowait()
        self.assertEqual(retry['review_attempt'],1);self.assertEqual(event.get('review_attempt',0),0)
        engine.schedule_retry({**event,'review_attempt':2})
        self.assertTrue(engine.retries.empty());self.assertEqual(engine.last,{})
    def test_surge_recent_trades_filters_time(self):
        event={**self.row,'type':'cex_surge'}
        fills={'code':'00000','data':[{'ts':str(self.now*1000),'price':'1','size':'5'},
               {'ts':str((self.now-100)*1000),'price':'19','size':'50'}]}
        with patch.object(c,'book',return_value={'bids':[['.1','10']],'valid_until':self.now+15}),patch.object(c,'fetch',return_value=fills):
            result=a.depth_review(event)
        self.assertEqual(result['recent_high_trade_count'],1);self.assertEqual(result['recent_high_trade_usdt'],5)
        self.assertFalse(result['high_bid_still_present'])
    def test_engine_cooldown_and_late_queue(self):
        engine=a.Engine(lambda e:None,lambda symbol:[])
        engine.scan(self.row)
        with patch.object(a.time,'time',return_value=self.now+5):
            engine.scan({**self.row,'observed_at':self.now+5,'price':1.3})
        self.assertEqual(engine.jobs.qsize(),1)
        engine.scan(self.row)
        self.assertEqual(engine.jobs.qsize(),1)

if __name__=='__main__':unittest.main()

