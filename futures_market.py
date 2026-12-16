"""Public Binance USDT crypto perpetual alerts. No account or trading endpoints."""
from stablecoins import futures_drop_threshold
import collections
import json
import math
import threading
import time
import urllib.request

LOCK=threading.Lock()
STATE={'connected':False,'updated':None,'symbols':0,'error':'等待合约行情启动',
       'market':'Binance USDT crypto perpetual','threshold_percent':25,'surge_threshold_percent':25,'crash_threshold_percent':50,'stable_crash_threshold_percent':25,'windows':[5,30,60,300]}

def status():
    with LOCK:return dict(STATE)

def fetch_catalogue():
    request=urllib.request.Request('https://fapi.binance.com/fapi/v1/exchangeInfo',headers={'User-Agent':'RadarFuturesRead/1.0'})
    with urllib.request.urlopen(request,timeout=12) as response:raw=response.read(4_000_001)
    if len(raw)>4_000_000:raise ValueError('合约目录过大')
    return json.loads(raw)

def catalogue(data):
    from asset_filter import excluded
    return {r['symbol']:r['baseAsset'] for r in data['symbols']
            if r.get('status')=='TRADING' and r.get('contractType')=='PERPETUAL'
            and r.get('quoteAsset')=='USDT' and r.get('underlyingType')=='COIN'
            and not excluded({'venue':'Binance','symbol':r.get('baseAsset','')})}

def qualifies(event,now):
    if event.get('type') not in ('futures_surge','futures_crash'):return False
    value=event.get('rise_percent') if event['type']=='futures_surge' else event.get('drop_percent')
    numbers=(value,event.get('price'),event.get('observed_at'),event.get('source_timestamp'))
    if any(isinstance(v,bool) or not isinstance(v,(float,int)) or not math.isfinite(v) for v in numbers):return False
    return bool(event.get('market_type')=='perpetual' and not event.get('stale') and value>=(25 if event['type']=='futures_surge' else futures_drop_threshold(event.get('symbol') or event.get('token')))
                and event['price']>0 and -5<=now-event['observed_at']<=90
                and -5<=now-event['source_timestamp']<=90)

class Detector:
    def __init__(self):
        self.history={};self.last={}
    def observe(self,item,allowed,now):
        symbol=item.get('s')
        if symbol not in allowed or item.get('st',1)!=1:return []
        try:price=float(item['c']);volume=float(item['q']);stamp=float(item['E'])/1000
        except (KeyError,TypeError,ValueError):return []
        if not all(math.isfinite(v) for v in (price,volume,stamp)) or price<=0 or volume<10000 or not -5<=now-stamp<=10:return []
        h=self.history.setdefault(symbol,collections.deque(maxlen=64))
        if h and stamp<=h[-1][0]:return []
        events=[]
        for seconds in (5,30,60,300):
            old=next((s for s in reversed(h) if stamp-seconds-5<=s[0]<=stamp-seconds),None)
            if old is None:continue
            change=(price/old[1]-1)*100
            direction='futures_surge' if change>=25 else 'futures_crash' if change<=-futures_drop_threshold(allowed[symbol]) else None
            if not direction or stamp-self.last.get((symbol,direction),-1e20)<600:continue
            self.last[(symbol,direction)]=stamp
            events.append({'type':direction,'market_type':'perpetual','venue':'Binance Futures',
                           'chain':'Binance Futures','symbol':allowed[symbol],'token':allowed[symbol],
                           'pair':symbol,'price':price,'old_price':old[1],'quote_symbol':'USDT',
                           'volume_h24':volume,'window_seconds':seconds,'actual_window_seconds':round(stamp-old[0],2),
                           'rise_percent' if direction=='futures_surge' else 'drop_percent':round(abs(change),2),
                           'observed_at':now,'source_timestamp':stamp,'stale':False,
                           'verification':'币安USDT永续合约最新成交价异常；非标记价格、非现货套利信号'})
        if not h or stamp-h[-1][0]>=5:h.append((stamp,price))
        return events
    def retain(self,allowed):
        self.history={s:h for s,h in self.history.items() if s in allowed}
        self.last={k:v for k,v in self.last.items() if k[0] in allowed}

def run(publish):
    import websocket
    detector=Detector();allowed={};refresh_at=0;backoff=5
    while True:
        ws=None
        try:
            if time.monotonic()>=refresh_at:
                allowed=catalogue(fetch_catalogue())
                if not allowed:raise ValueError('未取得可监控永续合约')
                detector.retain(allowed);refresh_at=time.monotonic()+3600
                with LOCK:STATE['symbols']=len(allowed)
            ws=websocket.create_connection('wss://fstream.binance.com/market/ws/!miniTicker@arr',timeout=5)
            with LOCK:STATE.update(connected=True,error='')
            last_message=time.monotonic();connected=last_message
            while time.monotonic()<refresh_at and time.monotonic()-connected<1800:
                try:raw=ws.recv()
                except websocket.WebSocketTimeoutException:
                    if time.monotonic()-last_message>20:raise ValueError('合约行情心跳超时')
                    continue
                if not raw or len(raw)>4_000_000:raise ValueError('合约行情无效')
                message=json.loads(raw)
                if not isinstance(message,list):continue
                now=time.time();last_message=time.monotonic()
                for item in message:
                    if not isinstance(item,dict):continue
                    for event in detector.observe(item,allowed,now):publish(event)
                with LOCK:STATE.update(updated=now,connected=True,error='')
                backoff=5
        except Exception:
            with LOCK:STATE.update(connected=False,error='合约行情连接或目录读取失败，正在重试')
        finally:
            if ws:
                try:ws.close()
                except Exception:pass
            with LOCK:STATE['connected']=False
        time.sleep(backoff);backoff=min(60,backoff*2)
