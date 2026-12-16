"""Read-only Alpha/CEX spread candidates; no orders or account endpoints."""
import collections
import concurrent.futures
import math
import re
import threading
import time
import cex_review
from asset_filter import excluded
from stablecoins import is_stablecoin

VENUE='Binance Alpha'
BASE='https://www.binance.com/bapi/defi/v1/public/'
TOKEN_URL=BASE+'wallet-direct/buw/wallet/cex/alpha/all/token/list'
LOCK=threading.Lock()
TOKENS={}
STATE={'updated':None,'error':'等待Alpha首次采样','tokens':0,'matched':0,'candidates':0,
       'reviewed':0,'poll_seconds':30,'threshold_percent':50,'stable_threshold_percent':20,'execution_enabled':False}
CHAINS={'1':'ethereum','56':'bsc','8453':'base','42161':'arbitrum','137':'polygon',
        '59144':'linea','5000':'mantle','534352':'scroll','324':'zksync'}

def status():
    with LOCK:return dict(STATE)

def number(v):
    if isinstance(v,bool):raise ValueError('无效数字')
    x=float(v)
    if not math.isfinite(x) or x<=0:raise ValueError('无效正数')
    return x

def catalogue(data):
    """Ambiguous symbols never silently select a different chain/contract."""
    grouped=collections.defaultdict(list)
    for row in data:
        symbol=str(row.get('symbol','')).upper()
        if not re.fullmatch(r'[A-Z0-9]{1,30}',symbol) or not re.fullmatch(r'ALPHA_\d+',str(row.get('alphaId',''))):continue
        if (row.get('offline') is not False or row.get('fullyDelisted') is True or row.get('stockState') is True
            or row.get('offsell') is True or str(row.get('denomination',1)) not in ('1','1.0')):continue
        chain=CHAINS.get(str(row.get('chainId')));ca=str(row.get('contractAddress',''))
        if not chain or not re.fullmatch(r'0x[0-9a-fA-F]{40}',ca) or int(ca[2:],16)==0:continue
        asset={**row,'symbol':symbol,'chain':chain,'contract':ca.lower(),'venue':VENUE}
        if excluded(asset):continue
        try:
            asset['price']=number(row['price']);asset['volume']=number(row['volume24h'])
        except (ValueError,TypeError,KeyError):continue
        if asset['volume']>=10000:grouped[symbol].append(asset)
    return {s:rs[0] for s,rs in grouped.items() if len(rs)==1}

def token(symbol):
    with LOCK:
        if STATE['updated'] is None or time.time()-STATE['updated']>75:raise ValueError('Alpha目录已过期')
        row=TOKENS.get(symbol)
        if not row:raise ValueError('Alpha身份不唯一或不支持该链')
        return dict(row)

def networks(symbol):
    row=token(symbol)
    # canTransfer=false is an explicit restriction; true does not prove an outbound route.
    return [{'name':row['chain'].upper(),'ca':row['contract'],'project_name':row.get('name'),
             'deposit':None,'withdraw':False if row.get('canTransfer') is False else None}]

def book(symbol):
    row=token(symbol);pair=row['alphaId']+'USDT';start=time.time()
    d=cex_review.unwrap(cex_review.fetch(BASE+'alpha-trade/fullDepth?symbol='+pair+'&limit=100'),'000000')
    if d.get('symbol')!=pair:raise ValueError('Alpha盘口交易对不符')
    now=time.time();stamp=number(d.get('T') or d.get('E'))/1000
    if now-start>10 or not -5<=now-stamp<=15:raise ValueError('Alpha盘口过期')
    sides=[]
    for side,reverse in (('bids',True),('asks',False)):
        levels=d.get(side)
        if not isinstance(levels,list) or not levels:raise ValueError('Alpha盘口为空')
        parsed=[(number(x[0]),number(x[1])) for x in levels]
        prices=[x[0] for x in parsed]
        if prices!=sorted(prices,reverse=reverse):raise ValueError('Alpha盘口顺序异常')
        sides.append([[str(x[0]),str(x[1])] for x in levels])
    if float(sides[0][0][0])>float(sides[1][0][0]):raise ValueError('Alpha盘口交叉')
    return {'bids':sides[0],'asks':sides[1],'observed_at':now,'source_timestamp':stamp,
            'valid_until':min(start+15,stamp+15)}

def candidates(tokens,peers,now):
    grouped=collections.defaultdict(list)
    for r in peers:
        if (r.get('venue') not in cex_review.VENUES or r.get('stale') or r.get('inverted')
            or r.get('quote_symbol')!='USDT' or not -5<=now-r.get('observed_at',0)<=45
            or r.get('volume_h24',0)<10000 or excluded(r)):continue
        try:p=number(r['price'])
        except (ValueError,TypeError,KeyError):continue
        t=tokens.get(r.get('symbol'))
        # A 15% preliminary gate allows movement between reference and actual order books.
        if t and max(p/t['price'],t['price']/p)>=(1.15 if is_stablecoin(r['symbol']) else 1.4):grouped[r['symbol']].append(r)
    return dict(grouped)

def run(publish,state,state_lock):
    import cex_anomalies
    peer_books={};peer_lock=threading.Lock()
    def peers(symbol):
        with peer_lock:return list(peer_books.get(symbol,[]))
    engine=cex_anomalies.Engine(publish,peers)
    for _ in range(2):threading.Thread(target=engine.worker,daemon=True).start()
    threading.Thread(target=engine.retry_worker,daemon=True).start()
    def inspect(symbol,rows):
        try:
            t=token(symbol);a=book(symbol);fresh=[]
            for r in rows:
                try:
                    b=cex_review.book(r['venue'],symbol)
                    if time.time()>min(a['valid_until'],b['valid_until']):continue
                    fresh.append({**r,'observed_at':b['observed_at'],'bid':number(b['bids'][0][0]),
                                  'ask':number(b['asks'][0][0]),'stale':False})
                except Exception:continue
            with peer_lock:peer_books[symbol]=fresh
            if fresh:
                engine.scan({'venue':VENUE,'symbol':symbol,'token':symbol,'pair':t['alphaId']+'USDT',
                    'key':VENUE+':'+t['alphaId'],'price':t['price'],'bid':number(a['bids'][0][0]),
                    'ask':number(a['asks'][0][0]),'volume_h24':t['volume'],'observed_at':a['observed_at'],
                    'quote_symbol':'USDT','stale':False,'contract':t['contract'],'alpha_chain':t['chain']})
            with LOCK:STATE['reviewed']+=1
        except Exception:
            with LOCK:STATE['book_failures']=STATE.get('book_failures',0)+1
    while True:
        start=time.monotonic()
        try:
            raw=cex_review.unwrap(cex_review.fetch(TOKEN_URL),'000000')
            if not isinstance(raw,list):raise ValueError('Alpha目录格式错误')
            tokens=catalogue(raw)
            if not tokens:raise ValueError('Alpha无可用EVM代币目录')
            with state_lock:rows=list(state.get('cex_rows',[]))
            work=candidates(tokens,rows,time.time())
            with LOCK:
                TOKENS.clear();TOKENS.update(tokens)
                STATE.update(updated=time.time(),tokens=len(tokens),matched=len({r['symbol'] for r in rows}&tokens.keys()),
                             candidates=len(work),error='')
            with peer_lock:peer_books.clear()
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(lambda item:inspect(*item),work.items()))
            with LOCK:STATE['cycle_seconds']=round(time.monotonic()-start,2)
        except Exception:
            with LOCK:STATE['error']='Alpha目录请求失败，保留状态并重试；过期数据不推送'
        time.sleep(max(1,30-(time.monotonic()-start)))
