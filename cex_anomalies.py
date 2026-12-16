"""Read-only CEX surge/cross-venue alerts, with a Bitget public ticker stream."""
import collections
import concurrent.futures
import functools
from decimal import Decimal,localcontext
import json
import math
import queue
import re
import threading
import time
import unicodedata
import cex_review
from stablecoins import spread_threshold
from asset_filter import excluded

LOCK=threading.Lock()
STATE={'connected':False,'updated':None,'subscribed':0,'error':'等待启动','reviews':[],'queue_dropped':0}

# Venue-specific public project evidence. These names do not verify CA or funding state.
PUBLIC_PROJECTS={
    ('OKX','EDGE'):{'id':'edgex','name':'edgeX','source':'https://www.okx.com/help/okx-to-list-edge-edgex-for-spot-trading'},
    ('Bitget','EDGE'):{'id':'edgex','name':'edgeX','source':'https://www.bitget.com/support/articles/12560603881797'},
    ('Gate','EDGE'):{'id':'definitive','name':'Definitive','source':'https://api.gateio.ws/api/v4/spot/currencies/EDGE'},
    ('Gate','EDGEX'):{'id':'edgex','name':'edgeX','source':'https://api.gateio.ws/api/v4/spot/currencies/EDGEX'},
}
# Full CA evidence returned by Gate's EDGE/EDGEX currency endpoints, checked 2026-11-30.
KNOWN_CONTRACT_PROJECTS={
    ('base','0xed6e000def95780fb89734c07ee2ce9f6dcaf110'):'definitive',
    ('ethereum','0xb0076de78dc50581770bba1d211ddc0ad4f2a241'):'edgex',
}

def known_project_conflict(symbol,venues):
    ids={PUBLIC_PROJECTS[(v,symbol)]['id'] for v in venues if (v,symbol) in PUBLIC_PROJECTS}
    return len(ids)>1

def known_dex_project_conflict(alert):
    if alert.get('type') not in ('indicative_spread','extreme_spread'):return False
    project=KNOWN_CONTRACT_PROJECTS.get((alert.get('chain'),str(alert.get('contract') or '').lower()))
    symbol=str(alert.get('symbol') or alert.get('token') or '').upper()
    reference=PUBLIC_PROJECTS.get((alert.get('best_venue'),symbol))
    return bool(project and reference and project!=reference['id'])

def status():
    with LOCK:return {**STATE,'reviews':list(STATE['reviews']),'surge_windows':[5,30,60],
                       'threshold_percent':25,'cross_spread_threshold_percent':50,'stable_cross_spread_threshold_percent':20,'execution_enabled':False}

def qualifies(a,now):
    kind=a.get('type')
    value=a.get('rise_percent') if kind=='cex_surge' else a.get('cex_spread_percent') if kind=='cex_cross_spread' else None
    price=a.get('price');observed=a.get('observed_at')
    if a.get('stale') or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (value,price,observed)):return False
    threshold=spread_threshold(a,cross=True) if kind=='cex_cross_spread' else 25
    return value>=threshold and price>0 and -5<=now-observed<=90

def cross_push_check(event,now):
    """A filtered market candidate, never an assertion of executable arbitrage."""
    if not qualifies(event,now):return False,'异常报价过期或跨平台价差未达当前阈值'
    review=event.get('cex_depth_review') or {}
    identity=review.get('asset_identity') or {}
    rows=identity.get('rows') or []
    expected={event.get('buy_venue'),event.get('sell_venue')}
    if len(expected)!=2 or None in expected:return False,'比较平台缺失'
    symbol=str(event.get('symbol') or event.get('token') or '').upper()
    if (known_project_conflict(symbol,expected) or identity.get('known_project_conflict') is True
            or identity.get('name_conflict') is True or identity.get('contract_conflict') is True):
        return False,'已知项目不同或CA冲突，禁止价差推送；资料缺失不能覆盖冲突'
    funding=funding_review(identity,event['buy_venue'],event['sell_venue'])
    if funding['status']=='blocked' or (review.get('funding_review') or {}).get('status')=='blocked':
        return False,'买入平台提现或卖出平台充值已确认关闭，禁止价差推送'
    complete=bool(rows) and {r.get('venue') for r in rows}==expected
    confirmed=complete and all(r.get('identity_verified') is True for r in rows)
    named=complete and identity.get('name_match') is True and identity.get('contract_conflict') is False
    missing=complete and identity.get('details_missing') is True and identity.get('name_conflict') is False and identity.get('contract_conflict') is False
    if 'Binance Alpha' in expected and not confirmed:return False,'Alpha跨平台比较尚未确认同链完整CA；不以同名代替资产身份'
    if 'Binance Alpha' in expected and not any(n.get('chain')==event.get('alpha_chain') and n.get('ca')==event.get('contract') for n in identity.get('common_contracts',[])):
        return False,'Alpha目录链CA与本次信号不一致，等待重新采样'
    if not confirmed and not named and not missing:return False,'平台项目名称不对应、CA冲突或缺少有效核验记录'
    until=review.get('book_valid_until')
    if isinstance(until,bool) or not isinstance(until,(int,float)) or not math.isfinite(until) or until<=now:
        return False,'最新盘口复核已过期或不可用'
    gap=review.get('current_reference_spread_percent')
    if isinstance(gap,bool) or not isinstance(gap,(int,float)) or not math.isfinite(gap) or gap<spread_threshold(event,cross=True):
        return False,'最新盘口价差未达当前阈值'
    for row in review.get('amounts',[]):
        try:
            net=Decimal(str(row.get('book_net_before_transfer_usdt')))
            if row.get('full_depth') is True and net.is_finite() and net>0:
                return True,('身份一致' if confirmed else '名称匹配候选，CA身份未确认' if named else '身份资料缺失候选，资产身份未确认')+'且最新盘口金额复核通过；转账及到账条件待核实'
        except Exception:pass
    return False,'未取得覆盖交易手续费预算的完整金额盘口'

class RiseDetector:
    def __init__(self):self.history=collections.defaultdict(collections.deque);self.last={}
    def observe(self,row,now):
        history=self.history[row['key']];events=[]
        if history and now<history[-1][0]:return []
        for seconds in (5,30,60):
            samples=[x for x in history if now-seconds-2<=x[0]<=now-seconds]
            if not samples:continue
            old=max(samples,key=lambda x:x[0])
            rise=(row['price']/old[1]-1)*100
            if rise>=25 and now-self.last.get(row['key'],-1e20)>=600:
                self.last[row['key']]=now
                events.append({**row,'type':'cex_surge','chain':row['venue'],'token':row['symbol'],
                               'old_price':old[1],'rise_percent':round(rise,2),'window_seconds':seconds})
                break
        if not history or now-history[-1][0]>=.5:history.append((now,row['price']))
        while history and history[0][0]<now-63:history.popleft()
        return events

def cross_signal(row,peers,now):
    if row.get('quote_symbol')!='USDT' or row.get('inverted') or row.get('stale'):return None
    markets=[row]+[p for p in peers if p.get('venue')!=row['venue'] and p.get('symbol')==row['symbol']]
    markets=[p for p in markets if p.get('quote_symbol')=='USDT' and not p.get('inverted') and not p.get('stale')
             and not excluded(p) and -5<=now-p.get('observed_at',0)<=45 and p.get('volume_h24',0)>=10000
             and all(isinstance(p.get(k),(int,float)) and math.isfinite(p[k]) and p[k]>0 for k in ('bid','ask'))
             and p['bid']<=p['ask']]
    options=[(100*(sell['bid']/buy['ask']-1),buy,sell) for buy in markets for sell in markets
             if buy['venue']!=sell['venue'] and (row['venue']!='Binance Alpha' or 'Binance Alpha' in (buy['venue'],sell['venue'])) and abs(buy['observed_at']-sell['observed_at'])<=10
             and not known_project_conflict(row['symbol'],(buy['venue'],sell['venue']))]
    if not options:return None
    gap,buy,sell=max(options,key=lambda x:x[0])
    if gap<spread_threshold(row,cross=True):return None
    return {**row,'type':'cex_cross_spread','chain':'CEX','token':row['symbol'],'price':sell['bid'],
            'observed_at':now,'cex_spread_percent':round(gap,2),'buy_venue':buy['venue'],'sell_venue':sell['venue'],
            'buy_pair':buy['pair'],'sell_pair':sell['pair'],'buy_ask':buy['ask'],'sell_bid':sell['bid'],
            'buy_sample_time':buy['observed_at'],'sell_sample_time':sell['observed_at'],
            'verification':'同代码参考价差；身份、充提与成交条件未核实'}

def buy_depth(asks,budget):
    levels=[]
    for level in asks or []:
        price,size=map(cex_review.gate_review.decimal,level[:2]);levels.append((price,size))
    if not levels:raise ValueError('未取得买入卖盘')
    if len({p for p,s in levels})!=len(levels):raise ValueError('盘口价格重复')
    left=budget;quantity=Decimal(0)
    for price,size in sorted(levels):
        spent=min(left,price*size);quantity+=spent/price;left-=spent
        if left==0:break
    return quantity,left

def recent_trades(venue,symbol):
    if venue=='Bitget':
        data=cex_review.unwrap(cex_review.fetch('https://api.bitget.com/api/v3/market/fills?category=SPOT&symbol='+symbol+'USDT&limit=100'),'00000')
        return [(float(f['ts'])/1000,float(f['price']),float(f['size'])) for f in data]
    if venue=='Binance':
        data=cex_review.fetch('https://api.binance.com/api/v3/trades?symbol='+symbol+'USDT&limit=100')
        return [(float(f['time'])/1000,float(f['price']),float(f['qty'])) for f in data]
    if venue=='OKX':
        data=cex_review.unwrap(cex_review.fetch('https://www.okx.com/api/v5/market/trades?instId='+symbol+'-USDT&limit=100'),'0')
        return [(float(f['ts'])/1000,float(f['px']),float(f['sz'])) for f in data]
    data=cex_review.gate_review.fetch('/spot/trades?currency_pair='+symbol+'_USDT&limit=100')
    return [(float(f['create_time']),float(f['price']),float(f['amount'])) for f in data]

def normalized_name(value):
    if not isinstance(value,str) or len(value)>160:return ''
    # Do not silently discard Chinese/other letters and compare just the remainder.
    if any(unicodedata.category(c).startswith('L') and not c.isascii() for c in value):return ''
    return re.sub('[^a-z0-9]','',value.lower())

def abbreviated_name_matches(left,right,symbol=''):
    a=normalized_name(left);b=normalized_name(right)
    if min(len(a),len(b))<2:return False
    if a==b==normalized_name(symbol):return False  # A ticker is not project-name evidence.
    if re.findall(r'\d+',a)!=re.findall(r'\d+',b):return False
    letters=iter(b)
    return all(any(c==letter for c in letters) for letter in a)

@functools.lru_cache(maxsize=1)
def project_catalogue():
    try:
        path=cex_review.pathlib.Path(__file__).resolve().parent/'data'/'project-names.json'
        data=json.loads(path.read_text(encoding='utf-8'))
        return data['names']
    except Exception:return {}

def match_project_names(names,symbol):
    normalized=[normalized_name(name) for name in names]
    if len(normalized)<2 or any(len(n)<2 for n in normalized):return False,''
    if len(set(normalized))==1:
        return (True,names[0]) if normalized[0]!=normalized_name(symbol) else (False,'')
    references={normalized_name(name):name for name in project_catalogue().get(symbol,[]) if normalized_name(name)}
    exact=set(normalized)&references.keys()
    # Two separately catalogued full project names must not be conflated as abbreviations.
    if len(exact)>1:return False,''
    candidates=[references[n] for n in (exact or references.keys())
                if all(abbreviated_name_matches(name,references[n],symbol) for name in names)]
    return (True,candidates[0]) if len(candidates)==1 else (False,'')

def project_name(venue,symbol,networks):
    names={n['project_name'].strip() for n in networks if isinstance(n.get('project_name'),str) and n['project_name'].strip()}
    if len(names)==1:return names.pop()
    if names:return ''
    if venue in ('Gate','Bitget'):
        try:
            name=cex_review.market(venue,symbol).get('full_name')
            if name:return name
        except Exception:pass
    return PUBLIC_PROJECTS.get((venue,symbol),{}).get('name','')

def funding_word(value):
    return '开放' if value is True else '关闭' if value is False else '未知'

def funding_networks(items):
    result=[]
    for item in items:
        name=str(item.get('name') or '未识别网络')[:60]
        chain=next((c for c,aliases in cex_review.ALIASES.items() if name.upper() in aliases),None)
        ca=str(item.get('ca') or '')
        full_ca=ca.lower() if re.fullmatch(r'0x[0-9a-fA-F]{40}',ca) and int(ca[2:],16)>0 else None
        deposit=cex_review.bool_status(item.get('deposit'));withdraw=cex_review.bool_status(item.get('withdraw'))
        delayed=cex_review.bool_status(item.get('withdraw_delayed'))
        result.append({'network':name,'chain':chain,'ca':full_ca,'deposit':deposit,'withdraw':withdraw,
                       'withdraw_delayed':delayed,'minimum_deposit':item.get('minimum'),
                       'summary':name+'：充值'+funding_word(deposit)+' / 提现'+funding_word(withdraw)+('（延迟）' if delayed else '')})
    return result

def funding_review(identity,buy_venue,sell_venue):
    """Publicized status of the outbound/inbound legs, not a transfer simulation."""
    rows={row['venue']:row for row in identity.get('rows',[])}
    buy=rows.get(buy_venue,{}).get('funding_networks',[])
    sell=rows.get(sell_venue,{}).get('funding_networks',[])
    routes=[]
    for outbound in buy:
        for inbound in sell:
            if not outbound.get('chain') or not outbound.get('ca'):continue
            if (outbound['chain'],outbound['ca'])!=(inbound.get('chain'),inbound.get('ca')):continue
            status='blocked' if outbound['withdraw'] is False or inbound['deposit'] is False else 'delayed' if outbound.get('withdraw_delayed') is True else 'open' if outbound['withdraw'] is True and inbound['deposit'] is True else 'unknown'
            routes.append({'chain':outbound['chain'],'ca':outbound['ca'],'withdraw':outbound['withdraw'],
                           'deposit':inbound['deposit'],'status':status})
    outbound_closed=bool(buy) and all(n.get('withdraw') is False for n in buy)
    inbound_closed=bool(sell) and all(n.get('deposit') is False for n in sell)
    state='open' if any(r['status']=='open' for r in routes) else 'blocked' if outbound_closed or inbound_closed or (routes and all(r['status']=='blocked' for r in routes)) else 'unknown'
    words={'open':'至少一条同链同CA通道的提现和充值均显示开放',
           'blocked':'买入平台全部已列出网络提现关闭、卖出平台全部已列出网络充值关闭，或已匹配通道均关闭',
           'unknown':'未确认可用的同链同CA充提通道（未知或延迟）'}
    return {'buy_venue':buy_venue,'sell_venue':sell_venue,'status':state,'routes':routes,
            'checked_at':identity.get('checked_at'),'summary':buy_venue+'提现 → '+sell_venue+'充值：'+words[state],
            'note':'平台接口状态，资料可能缓存60秒；未验证账户限制、实际转账和到账时间。'}

def identity_review(venues,symbol):
    """Confirm only a shared, complete EVM CA on a recognized common network."""
    evidence={};rows=[];known_conflict=known_project_conflict(symbol,venues)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        def load(venue):
            try:items=cex_review.networks(venue,symbol);failed=False
            except Exception:items=[];failed=True
            return items,project_name(venue,symbol,items),failed
        jobs={v:pool.submit(load,v) for v in sorted(venues)}
        for venue,job in jobs.items():
            keys=set();reason='未找到可交叉核实的链和完整CA'
            name='';items=[]
            try:
                items,name,failed=job.result()
                if failed:reason='网络资料不可用或未配置只读API，身份待核实'
                for n in items:
                    ca=str(n.get('ca') or '')
                    if not re.fullmatch(r'0x[0-9a-fA-F]{40}',ca) or int(ca[2:],16)==0:continue
                    for chain,aliases in cex_review.ALIASES.items():
                        if str(n.get('name') or '').upper() in aliases:keys.add((chain,ca.lower()))
            except Exception:
                reason='网络资料不可用或未配置只读API，身份待核实'
            evidence[venue]=keys
            funding=funding_networks(items)
            rows.append({'venue':venue,'identity_verified':False,'project_name':name,'reason':reason,
                         'project_reference':PUBLIC_PROJECTS.get((venue,symbol)),
                         'funding_networks':funding,'funding_summary':'；'.join(n['summary'] for n in funding) if funding else '充提状态未知（接口不可用、未配置或未返回网络）'})
    common=set.intersection(*evidence.values()) if len(evidence)>=2 else set()
    if common and not known_conflict:
        for row in rows:row.update(identity_verified=True,reason='交易所返回的同链完整CA一致')
    names=[row['project_name'] for row in rows]
    name_match,reference_name=match_project_names(names,symbol)
    chains=[{chain for chain,ca in keys} for keys in evidence.values()]
    shared_chains=set.intersection(*chains) if len(chains)>=2 else set()
    conflict=not common and any(not set.intersection(*[{ca for c,ca in keys if c==chain} for keys in evidence.values()]) for chain in shared_chains)
    name_conflict=known_conflict or (not common and len(names)>=2 and all(names) and not name_match)
    details_missing=any(not row['project_name'] or not evidence[row['venue']] for row in rows)
    return {'rows':rows,'all_confirmed':bool(common) and not known_conflict,'checked_at':time.time(),
            'name_match':name_match,'name_reference':reference_name,'contract_conflict':conflict,
            'name_conflict':bool(name_conflict),'known_project_conflict':known_conflict,'details_missing':details_missing,
            'common_contracts':[{'chain':chain,'ca':ca} for chain,ca in sorted(common)]}


def depth_review(event):
    venue=event.get('sell_venue') or event['venue'];symbol=event['symbol']
    result={'checked_at':time.time(),'executable':False,'sell_venue':venue,'amounts':[]}
    books={}
    wanted={venue}
    if event['type']=='cex_cross_spread':wanted.add(event['buy_venue'])
    if event['type']=='cex_cross_spread':
        result['asset_identity']=identity_review(wanted,symbol)
        result['funding_review']=funding_review(result['asset_identity'],event['buy_venue'],venue)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures={pool.submit(cex_review.book,v,symbol):v for v in wanted}
        for f,v in futures.items():
            try:books[v]=f.result()
            except Exception:result.setdefault('errors',[]).append(v+'最新盘口查询失败')
    sell=books.get(venue)
    if sell:
        result['current_best_bid']=sell['bids'][0][0] if sell['bids'] else None
        result['book_valid_until']=min(b['valid_until'] for b in books.values())
    if event['type']=='cex_surge':
        if sell and sell['bids']:
            result['high_bid_still_present']=float(sell['bids'][0][0])>=event['price']*.95
        try:
            fills=recent_trades(venue,symbol)
            recent=[(stamp,price,size) for stamp,price,size in fills if all(math.isfinite(v) for v in (stamp,price,size))
                    and price>0 and size>0 and -5<=time.time()-stamp<=60]
            result['recent_trade_count']=len(recent)
            result['recent_high_trade_count']=sum(price>=event['price']*.95 for stamp,price,size in recent)
            result['recent_high_trade_usdt']=sum(price*size for stamp,price,size in recent if price>=event['price']*.95)
            result['trade_scope']='最近100笔中的60秒内成交，不代表该分钟全部成交'
        except Exception:result.setdefault('errors',[]).append('最近成交查询失败')
        return result
    buy=books.get(event['buy_venue'])
    if not buy or not sell:return result
    result['current_reference_spread_percent']=round((float(sell['bids'][0][0])/float(buy['asks'][0][0])-1)*100,3) if sell['bids'] and buy.get('asks') else None
    with localcontext() as context:
        context.prec=80
        for amount in (50,100):
            try:
                fee_buy,_=cex_review.fee_setting(event['buy_venue']);fee_sell,_=cex_review.fee_setting(venue)
                quantity,left=buy_depth(buy['asks'],Decimal(amount)/(1+fee_buy/100))
                depth=cex_review.gate_review.sell_depth(sell['bids'],quantity)
                complete=left==0 and Decimal(depth['unfilled_quantity'])==0
                net=Decimal(depth['gross_usdt'])*(1-fee_sell/100)-amount
                result['amounts'].append({'input_usdt':amount,'quantity':str(quantity),'full_depth':complete,
                                         'book_net_before_transfer_usdt':str(net) if complete else None,
                                         'fee_note':'示例/配置费率预算；未扣提现、转账、代币税和汇率成本'})
            except Exception:result['amounts'].append({'input_usdt':amount,'error':'金额盘口测算失败'})
    result['verification']='盘口仅作同代码比较；资产身份、充提、余额和费用未完整验证，不可直接套利'
    return result

class Engine:
    def __init__(self,publish,peers):
        self.publish=publish;self.peers=peers;self.rises=RiseDetector();self.last={}
        self.jobs=queue.Queue(maxsize=40);self.guard=threading.Lock()
        self.retries=queue.PriorityQueue(maxsize=40);self.retry_sequence=0
    def schedule_retry(self,event):
        attempt=event.get('review_attempt',0)
        if attempt>=2 or time.time()-event['observed_at']>65:return
        retry={**event,'review_attempt':attempt+1}
        with self.guard:
            self.retry_sequence+=1
            try:self.retries.put_nowait((time.monotonic()+20,self.retry_sequence,retry))
            except queue.Full:
                with LOCK:STATE['queue_dropped']+=1
    def retry_worker(self):
        while True:
            due,sequence,event=self.retries.get()
            try:
                while time.monotonic()<due:time.sleep(max(0,min(1,due-time.monotonic())))
                if qualifies(event,time.time()):
                    try:self.jobs.put_nowait(event)
                    except queue.Full:
                        with LOCK:STATE['queue_dropped']+=1
            finally:self.retries.task_done()
    def scan(self,row):
        now=time.time()
        if row.get('stale') or row.get('volume_h24',0)<10000 or row.get('quote_symbol')!='USDT' or excluded(row):return
        if not isinstance(row.get('price'),(float,int)) or not math.isfinite(row['price']) or row['price']<=0:return
        if not -5<=now-row.get('observed_at',0)<=45:return
        with self.guard:
            events=[] if row['venue']=='Binance Alpha' else self.rises.observe(row,row['observed_at'])
            cross=cross_signal(row,self.peers(row['symbol']),now)
            if cross:
                key=(cross['symbol'],cross['buy_venue'],cross['sell_venue'])
                if now-self.last.get(key,-1e20)>=600:self.last[key]=now;events.append(cross)
            for event in events:
                try:self.jobs.put_nowait(event)
                except queue.Full:
                    with LOCK:STATE['queue_dropped']+=1
    def worker(self):
        while True:
            event=self.jobs.get()
            try:
                if not qualifies(event,time.time()):continue
                try:review=depth_review(event)
                except Exception:review={'error':'盘口复核失败','executable':False}
                if not qualifies(event,time.time()):continue
                if review.get('book_valid_until',0)<time.time():
                    review['high_bid_still_present']=False
                    review['current_reference_spread_percent']=None
                    review.setdefault('errors',[]).append('盘口复核已过期，请重新查询')
                    for row in review.get('amounts',[]):row.update(book_net_before_transfer_usdt=None,full_depth=False)
                event['cex_depth_review']=review
                if event['type']=='cex_cross_spread':
                    event['push_cross_eligible'],event['push_cross_reason']=cross_push_check(event,time.time())
                    if not event['push_cross_eligible']:self.schedule_retry(event)
                self.publish(event)
                with LOCK:
                    STATE['reviews'].insert(0,event);del STATE['reviews'][60:]
                print('CEX_ANOMALY',json.dumps(event,ensure_ascii=False),flush=True)
            except Exception:
                with LOCK:STATE['error']='异常提醒处理失败，后续监控继续'
            finally:self.jobs.task_done()

def bitget_stream(engine,state,state_lock):
    # Partition the whole eligible catalogue; never truncate it to the WS channel limit.
    import cex_market
    while True:
        try:
            instruments=cex_review.unwrap(cex_review.fetch('https://api.bitget.com/api/v3/market/instruments?category=SPOT'),'00000')
            allowed={p['symbol'] for p in instruments if p.get('category')=='SPOT' and p.get('status')=='online'
                     and p.get('quoteCoin')=='USDT' and p.get('isReality')=='no'
                     and p.get('instrumentType','crypto')=='crypto' and p.get('symbolType','crypto')=='crypto'
                     and not excluded({'venue':'Bitget','symbol':p.get('baseCoin','')})}
            if not allowed:raise ValueError('没有合格交易对')
            cex_market.BITGET_ACTIVE=allowed
            symbols=sorted(allowed);groups=[symbols[i:i+900] for i in range(0,len(symbols),900)]
            with LOCK:STATE.update(subscribed=len(symbols),connections=len(groups))
            for i,group in enumerate(groups):
                threading.Thread(target=_bitget_connection,args=(engine,state,state_lock,group,i),daemon=True).start()
            return
        except Exception:
            with LOCK:STATE['error']='Bitget实时目录读取失败，稍后重试；轮询继续补充'
            time.sleep(30)

_CONNECTED=set()
def _bitget_connection(engine,state,state_lock,symbols,connection_id):
    try:import websocket
    except ImportError:
        with LOCK:STATE['error']='实时行情库未安装；使用轮询补充'
        return
    from cex_market import normalize
    backoff=5
    while True:
        ws=None
        try:
            allowed=set(symbols)
            ws=websocket.create_connection('wss://ws.bitget.com/v3/ws/public',timeout=5)
            for start in range(0,len(symbols),20):
                ws.send(json.dumps({'op':'subscribe','args':[{'instType':'spot','topic':'ticker','symbol':s} for s in symbols[start:start+20]]}))
                time.sleep(.15)
            with LOCK:
                _CONNECTED.add(connection_id)
                STATE.update(connected=len(_CONNECTED)==STATE['connections'],active_connections=len(_CONNECTED),
                             error='' if len(_CONNECTED)==STATE['connections'] else '部分实时连接仍在重连')
            quotes={};last_ping=time.monotonic();last_pong=last_ping;flush=0;connected=time.monotonic()
            while time.monotonic()-connected<1800:
                if time.monotonic()-last_ping>=25:ws.send('ping');last_ping=time.monotonic()
                if time.monotonic()-last_pong>65:raise ValueError('Bitget心跳超时')
                try:raw=ws.recv()
                except websocket.WebSocketTimeoutException:continue
                if raw=='pong':last_pong=time.monotonic();continue
                if not raw:raise ValueError('Bitget连接关闭')
                if len(raw)>2_000_000:raise ValueError('实时消息过大')
                message=json.loads(raw)
                if message.get('event')=='error':raise ValueError('Bitget订阅被拒绝')
                arg=message.get('arg',{})
                if arg.get('instType')!='spot' or arg.get('topic')!='ticker' or arg.get('symbol') not in allowed:continue
                symbol=arg['symbol'];stamp=message.get('ts')
                data=[{**item,'symbol':symbol,'ts':stamp,'category':'SPOT'} for item in message.get('data',[])]
                now=time.time()
                rows=normalize('Bitget',{'code':'00000','data':data},now)
                for row in rows:
                    if not row.get('inverted'):quotes[row['pair']]=row;engine.scan(row)
                with LOCK:STATE.update(updated=now)
                backoff=5
                if time.monotonic()-flush>=1:
                    with state_lock:
                        state['cex_rows']=[r for r in state.get('cex_rows',[]) if r.get('venue')!='Bitget' or r['pair'] not in quotes]+list(quotes.values())
                        state.setdefault('cex_counts',{})['Bitget']=sum(r['venue']=='Bitget' for r in state['cex_rows'])
                    flush=time.monotonic()
        except Exception:
            with LOCK:STATE.update(connected=False,error='Bitget实时连接中断，正在重连；轮询继续补充')
        finally:
            with LOCK:
                _CONNECTED.discard(connection_id)
                STATE.update(connected=False,active_connections=len(_CONNECTED))
            if ws:
                try:ws.close()
                except Exception:pass
        time.sleep(backoff);backoff=min(60,backoff*2)

def start(publish,state,state_lock):
    # Build the peer index at most once per second, not once per WebSocket tick.
    index={};updated=[0]
    def peers(symbol):
        if time.monotonic()-updated[0]>=1:
            with state_lock:rows=list(state.get('cex_rows',[]))
            index.clear()
            for row in rows:index.setdefault(row['symbol'],[]).append(row)
            updated[0]=time.monotonic()
        return index.get(symbol,[])
    engine=Engine(publish,peers)
    for _ in range(2):threading.Thread(target=engine.worker,daemon=True).start()
    threading.Thread(target=engine.retry_worker,daemon=True).start()
    threading.Thread(target=bitget_stream,args=(engine,state,state_lock),daemon=True).start()
    return engine

