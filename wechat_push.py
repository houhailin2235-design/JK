from asset_filter import excluded
"""PushPlus transport. Token remains server-side; no token is included in status/logs."""
import collections,datetime,json,os,pathlib,queue,re,threading,time,urllib.request
import push_quality
from stablecoins import spread_threshold,dex_drop_threshold,dex_spread_reached
from runtime_paths import STATE_ROOT
ROOT=pathlib.Path(__file__).resolve().parent
SECRET=STATE_ROOT/'pushplus.local.json'
USAGE=STATE_ROOT/'pushplus-usage.json'
LOCK=threading.Lock()
DAILY_LIMIT=2000
REQUEST_INTERVAL=3
JOBS=queue.Queue(maxsize=200)
LAST={}
STATUS={'last_result':'尚未测试'}

def settings():
    if os.environ.get('PUSHPLUS_TOKEN'):
        return {'token':os.environ['PUSHPLUS_TOKEN'],'enabled':os.environ.get('PUSH_ENABLED','false').lower()=='true'}
    if not SECRET.exists():return {}
    return json.loads(SECRET.read_text(encoding='utf-8'))

def save(token,enabled):
    current=settings()
    token=token.strip() or current.get('token','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,200}',token):raise ValueError('Token格式无效，请复制一对一消息页的Token')
    with LOCK:
        temp=SECRET.with_suffix('.tmp');temp.write_text(json.dumps({'token':token,'enabled':bool(enabled)}),encoding='utf-8');temp.replace(SECRET)

def status():
    config=settings()
    with LOCK:return {'configured':bool(config.get('token')),'enabled':config.get('enabled',False),**STATUS,'daily_limit':DAILY_LIMIT,'cooldown_minutes':10,'clawbot_spread_enabled':os.environ.get('CLAWBOT_SPREAD_ENABLED','false').lower()=='true'}

def qualifies(a):
    if a.get("type")=="newsflash":return bool(a.get("news_id"))
    if a.get('venue')=='KuCoin' or a.get('chain')=='KuCoin' or a.get('buy_venue')=='KuCoin' or a.get('sell_venue')=='KuCoin':return False
    if excluded(a):return False
    if a.get('type') in ('futures_surge','futures_crash'):
        from futures_market import qualifies as futures_qualifies
        return futures_qualifies(a,time.time())
    if a.get('type') in ('indicative_spread','extreme_spread'):
        from cex_anomalies import known_dex_project_conflict
        if a.get('known_project_conflict') is True or known_dex_project_conflict(a):return False
    if a.get('type')=='cex_cross_spread':
        from cex_anomalies import cross_push_check
        return cross_push_check(a,time.time())[0]
    if a.get('type') in ('cex_surge','cex_cross_spread'):
        from cex_anomalies import qualifies as anomaly_qualifies
        return anomaly_qualifies(a,time.time())
    if a.get('type')=='cex_crash':return push_quality.cex_qualifies(a,time.time())
    if a.get('type') in push_quality.TYPES:
        if not a.get('push_liquidity_verified') or a.get('push_pool_liquidity',0)<50000 or not -5<=time.time()-a.get('push_pool_observed_at',0)<=90:return False
    if a.get('type')=='arb_candidate':return bool(a.get('positive_quote_rechecked') and a.get('buffered_net_usdt',0)>0 and 0<=time.time()-a.get('observed_at',0)<=90)
    spread=not a.get('quarantine_reason') and a.get('type')=='indicative_spread' and a.get('spread_identity')=='verified' and dex_spread_reached(a)
    crash=a.get('type') in ('cex_crash','multi_pool_price_drop') and a.get('drop_percent',0)>=dex_drop_threshold(a)
    extreme=a.get('type')=='extreme_spread' and a.get('indicative_spread_percent',0)>300
    return spread or crash or extreme

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def send(title,content,test=False,channel='wechat'):
    if channel not in ('wechat','clawbot'):raise ValueError('推送渠道无效')
    config=settings()
    if not config.get('token'):raise ValueError('请先保存Token')
    if not test and not config.get('enabled'):return
    with LOCK:
        today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
        usage=json.loads(USAGE.read_text()) if USAGE.exists() else {}
        if usage.get('date')!=today:usage={'date':today,'count':0,'last':0}
        if usage['count']>=DAILY_LIMIT:raise ValueError('已到本地每日2000次会员上限')
        if time.time()-usage.get('last',0)<REQUEST_INTERVAL:raise ValueError('发送过快，请3秒后再试')
        usage.update(count=usage['count']+1,last=time.time())
        USAGE.write_text(json.dumps(usage),encoding='utf-8')
    body=json.dumps({'token':config['token'],'title':title,'content':content,'template':'txt','channel':channel}).encode()
    req=urllib.request.Request('https://www.pushplus.plus/send',data=body,headers={'Content-Type':'application/json','User-Agent':'LocalCrashMonitor/1.0'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=12) as response:result=json.load(response)
    except Exception:
        with LOCK:STATUS['last_result']='发送请求失败；未自动重试，请检查网络或服务状态'
        raise ValueError('发送请求失败；未自动重试') from None
    ok=result.get('code')==200
    with LOCK:
        STATUS['last_result']=channel+'：'+('服务已受理，等待微信送达（不是送达确认）' if ok else '服务拒绝，错误码 '+str(result.get('code')))
        STATUS[channel+'_result']=STATUS['last_result']
    if not ok:raise ValueError(STATUS['last_result'])
    return status()

def prepare(alert):
    if alert.get('type') in ('indicative_spread','extreme_spread'):
        from cex_anomalies import known_dex_project_conflict
        alert['known_project_conflict']=known_dex_project_conflict(alert)
    if alert.get('type') not in push_quality.TYPES:return
    if alert.get('type')=='cex_crash':
        alert.update(push_quality.evaluate(alert,[],{},time.time()))
        return
    import monitor
    with monitor.LOCK:pools=list(monitor.STATE.get('pairs',[]))
    config=json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
    alert.update(push_quality.evaluate(alert,pools,config,time.time()))

def enqueue(alert):
    if alert.get('type') in push_quality.TYPES and 'push_liquidity_verified' not in alert:prepare(alert)
    if not qualifies(alert) or not settings().get('enabled'):return
    key=('news:'+alert['news_id']) if alert.get('type')=='newsflash' else alert.get('chain','')+':'+(alert.get('contract') or alert.get('pair') or alert.get('token',''))
    if alert.get('type')=='arb_candidate':key='arb:'+key
    if alert.get('type') in ('futures_surge','futures_crash'):key=alert['type']+':'+key
    if alert.get('type') in ('cex_surge','cex_cross_spread'):key=alert['type']+':'+key+':'+alert.get('buy_venue','')+':'+alert.get('sell_venue','')
    if time.time()-LAST.get(key,0)<600:return
    try:JOBS.put_nowait(dict(alert));LAST[key]=time.time()
    except queue.Full:
        with LOCK:STATUS['last_result']='推送队列已满，本条未发送'

def worker():
    while True:
        a=JOBS.get()
        try:
            if a.get('type') in push_quality.TYPES:prepare(a)
            if a.get('type')=='arb_candidate':
                if qualifies(a):send(a['news_title'],a['news_content'])
            elif a.get('type')=='newsflash':
                send(a['news_title'],a['news_content'])
            else:
                send_market(a)
        except Exception as e:
            with LOCK:STATUS['last_result']=str(e) if isinstance(e,ValueError) else '推送失败'
        finally:JOBS.task_done()
        time.sleep(REQUEST_INTERVAL)

def channels_for(a):
    channels=['wechat']
    if (os.environ.get('CLAWBOT_SPREAD_ENABLED','false').lower()=='true'
            and a.get('type') in ('indicative_spread','extreme_spread') and qualifies(a)):
        channels.append('clawbot')
    return channels

def send_market(a):
    if not qualifies(a):return
    is_spread=a.get('type') in ('indicative_spread','extreme_spread')
    amount=a.get('indicative_spread_percent',0) if is_spread else a.get('drop_percent',0)
    title=f"{'极端价差⚠待核实' if a.get('type')=='extreme_spread' else '参考价差（非净利润）' if is_spread else '下跌'} {amount:.2f}% · {a.get('token','')}"
    content='\n'.join([f"链：{a.get('chain','')}",f"平台：{a.get('best_venue','')} {a.get('cex','')}",f"{'参考价差' if is_spread else '监测跌幅'}：{amount}%",f"类型：{a.get('verification',a.get('type',''))}",f"链上参考链：{a.get('push_pool_chain','')}",f"CA：{a.get('push_pool_ca') or a.get('contract','')}",f"链上参考池流动性：${a.get('push_pool_liquidity',0):,.2f}",f"池子：{a.get('push_pool_url') or a.get('url','')}",'仅通过采样时流动性过滤，未验证可成交金额、充提及净利润。'])
    if a.get('type')=='cex_crash':
        title=f"{'稳定币下跌' if push_quality.alert_threshold(a)==5 else '交易所暴跌'} {amount:.2f}% · {a.get('token','')}"
        content='\n'.join([f"平台：{a.get('venue') or a.get('chain','')}",f"交易对：{a.get('pair','')}",
                            f"监测跌幅：{amount:.2f}%",f"监测窗口：{a.get('window_seconds','未知')}秒",
                            f"窗口参考价：{a.get('old_price','未知')}",f"最新参考价：{a.get('price','未知')} {a.get('quote_symbol','USDT')}",
                            *(['报价方向：原交易对反向换算'] if a.get('inverted') else []),
                            '交易所行情独立提醒；不依赖链上池验证，不代表可套利。'])
    if a.get('type') in ('cex_surge','cex_cross_spread'):
        surge=a['type']=='cex_surge'
        value=a.get('rise_percent') if surge else a.get('cex_spread_percent')
        title=f"{'短时拉升' if surge else '跨平台价差⚠待核实'} {value:.2f}% · {a.get('token','')}"
        lines=[f"检测时间：{datetime.datetime.fromtimestamp(a.get('observed_at',time.time()),datetime.timezone(datetime.timedelta(hours=8))).isoformat()}"]
        if surge:
            lines.extend([f"平台：{a.get('venue')} {a.get('pair')}",f"窗口：{a.get('window_seconds')}秒",
                          f"参考价：{a.get('old_price')} → {a.get('price')}"])
        else:
            lines.extend([f"买入参考：{a.get('buy_venue')} 卖一 {a.get('buy_ask')}",
                          f"卖出参考：{a.get('sell_venue')} 买一 {a.get('sell_bid')}"])
        if 'Binance Alpha' in (a.get('buy_venue'),a.get('sell_venue')):
            lines.extend(['Alpha与普通现货分区比较；非已确认套利。',f"Alpha链：{a.get('alpha_chain','查看下方同链CA')} / CA：{a.get('contract','查看下方同链CA')}",'Alpha转出/充值及跨链兑换需要单独确认；盘口利润预算未包含这些成本。'])
        review=a.get('cex_depth_review',{})
        identity=review.get('asset_identity')
        if identity:
            rows=identity.get('rows',[])
            confirmed=bool(rows) and all(r.get('identity_verified') is True for r in rows)
            name_candidate=identity.get('name_match') is True and identity.get('contract_conflict') is False
            if not surge and name_candidate and not confirmed:title=f"跨平台价差·名称匹配候选 {value:.2f}% · {a.get('token','')}"
            missing_candidate=identity.get('details_missing') is True and identity.get('name_conflict') is False and identity.get('contract_conflict') is False
            if not surge and missing_candidate and not confirmed and not name_candidate:title=f"跨平台价差·身份待核实候选 {value:.2f}% · {a.get('token','')}"
            lines.append('资产身份：'+('全部已确认（本次比较平台）' if confirmed else '名称匹配候选，CA未确认' if name_candidate else '身份资料缺失，未确认同一资产' if missing_candidate else '待核实 / 部分已确认'))
            for row in rows:
                lines.append(row['venue']+' · '+(row.get('project_name') or '项目全称未知')+'：'+('已确认' if row.get('identity_verified') is True else 'CA待核实')+'；'+row.get('reason',''))
                lines.append(row['venue']+'充提：'+row.get('funding_summary','未知'))
                if row.get('project_reference'):lines.append('项目名称依据：'+row['project_reference']['source'])
        funding=review.get('funding_review')
        if funding:
            lines.append('核对时充提：'+funding['summary'])
            lines.append(funding['note'])
            if funding.get('status')=='blocked':title+='（充提受限）'
        lines.append(f"复核时买一：{review.get('current_best_bid','未取得')}")
        if surge:
            lines.append('高价买盘仍接近异常价' if review.get('high_bid_still_present') else '高价买盘未确认或已回落，可能是瞬时插针')
            lines.append(f"最近60秒高价成交：{review.get('recent_high_trade_count','未知')}笔 / {review.get('recent_high_trade_usdt','未知')} USDT")
        else:
            current=review.get('current_reference_spread_percent')
            lines.append(f"最新盘口参考价差：{current if current is not None else '未取得'}%")
            if current is not None and current<spread_threshold(a,cross=True):lines.append('当前价差已低于提醒阈值，已不符合跨平台提醒条件')
            for row in review.get('amounts',[]):
                lines.append(f"{row['input_usdt']} USDT盘口测算：{row.get('book_net_before_transfer_usdt','未取得')}（转账前预算差额）")
        lines.extend(review.get('errors',[]))
        lines.append('仅行情异常：同代码不等于同资产，充提、手续费、转账及到账风险未完整验证，不代表可套利。')
        content='\\n'.join(lines)
    if a.get('type') in ('futures_surge','futures_crash'):
        rise=a['type']=='futures_surge';value=a.get('rise_percent') if rise else a.get('drop_percent')
        title=f"币安合约{'暴涨' if rise else '暴跌'} {value:.2f}% · {a.get('token','')}"
        content='\n'.join([f"市场：币安USDT永续合约 · {a.get('pair')}",
            f"窗口：{a.get('window_seconds')}秒（实际采样间隔{a.get('actual_window_seconds')}秒）",
            f"成交参考价：{a.get('old_price')} → {a.get('price')} USDT",
            '涨跌指合约价格变化，不是杠杆收益；非标记价格，未核实可成交盘口，不代表现货套利。'])
    errors=[]
    for i,channel in enumerate(channels_for(a)):
        if i:time.sleep(REQUEST_INTERVAL)
        try:send(title,content,channel=channel)
        except Exception:
            errors.append(channel+'推送失败，未自动重试')
    if errors:
        with LOCK:STATUS['last_result']='；'.join(errors)

