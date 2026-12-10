"""Authenticated MintGo notification relay; no wallet secrets or trading code."""
import json,re,time,threading,unicodedata
from runtime_paths import STATE_ROOT
import wechat_push
LOCK=threading.Lock()
STATE=STATE_ROOT/'mintgo-notifications.json'
CHAINS={'ethereum','base','elysium','robinhood'}
FOLLOW_REASONS={
    'free_slots_busy':'当前免费名额或可用槽位暂时不足，未签名；后续扫描会重新检查',
    'price_feed_unavailable':'原生币美元报价暂不可用或已过期；为保持累计1美元Gas上限暂停执行，报价恢复后继续',
    'simulation_service_unavailable':'只读交易模拟节点暂不可用，未签名，恢复后继续',
    'unsafe_free_mint':'模拟结果包含额外资产动作或非预期NFT，未签名，需要进一步审核',
    'contract_code_changed':'合约当前运行代码与已审核版本不一致，未签名，等待重新审核',
    'reservation_capacity_full':'该合约必须先 reserve 预约，再 mint。已铸造数量与已预约数量之和已达供应上限，当前无法新预约；本地钱包无有效预约，直接 mint 会回退。本次未执行预约或 Mint。',
    'configuration_test':'目标钱包跟随提醒接口测试。实际自动运行状态以云端服务为准。',
    'unsupported_contract_needs_review':'已发现目标钱包 Mint，但该合约入口尚未适配，暂未执行自动跟随；这不代表已确认收费或存在资格限制',
    'paid_mint':'当前 Mint 需要支付费用',
    'free_price_unverified':'无法确认当前 Mint 免费',
    'holder_or_allowlist_required':'需要持币、白名单或其他资格',
    'over_gas_budget':'预计 Gas 将超过每钱包每链本次累计 1 美元上限',
    'wallet_gas_budget_exhausted':'该钱包该链本次 Gas 预算已耗尽',
    'simulation_failed':'当前钱包的交易模拟或条件核对未通过，未签名；尚不能据此认定有白名单或持币限制',
    'insufficient_gas_balance':'钱包原生币余额不足以支付 Gas',
    'source_verification_failed':'目标钱包 Mint 证据未通过确认或链上复核',
    'mint_not_active':'公开 Mint 尚未开始或已经结束',
    'wallet_pending_or_requires_review':'钱包存在待确认交易或需要核对的记录，暂停新交易',
    'wallet_already_minted':'本钱包此前已经 Mint 过该项目，本次未重复 Mint',
    'execution_failed':'执行未完成；需要核对账本及链上记录，不自动重发',
    'monitor_rpc_unavailable':'监控或链上依赖暂不可用，跟随检查暂停，恢复后继续',
    'read_only_mode':'本地签名未开启，仅完成只读模拟',
    'chain_not_caught_up':'目标钱包交易扫描正在追赶区块，可能延迟发现 Mint'
}
def accept(body):
    if not isinstance(body,dict) or body.get('type') not in ('mint_confirmed','holder_eligible','follow_mint_blocked'):raise ValueError('Invalid notification type')
    chain=body.get('chain');contract=body.get('contract','')
    if chain not in CHAINS or not re.fullmatch(r'0x[0-9a-fA-F]{40}',contract):raise ValueError('Invalid chain or contract')
    if not isinstance(body.get('observedAt'),(int,float)) or not 0<=time.time()-body['observedAt']<=300:raise ValueError('Stale notification')
    if body['type']=='mint_confirmed':
        tx=body.get('transactionHash','');wallet=body.get('wallet','');token=body.get('tokenId','')
        if not re.fullmatch(r'0x[0-9a-fA-F]{64}',tx) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',wallet) or not re.fullmatch(r'[0-9]{1,78}',token):raise ValueError('Invalid confirmed mint')
        key=chain+':mint:'+tx.lower()
        title='MintGo：NFT Mint 已确认'
        text=f'链：{chain}\nNFT 合约：{contract}\n编号：{token}\n钱包：{wallet}\n交易：{tx}\n由本地账本核对回执和确认数；不代表已卖出。'
    elif body['type']=='follow_mint_blocked':
        reason=body.get('reason');wallet=body.get('wallet','');source=body.get('sourceWallet','');tx=body.get('sourceTransactionHash','')
        if reason not in FOLLOW_REASONS or (wallet and not re.fullmatch(r'0x[0-9a-fA-F]{40}',wallet)) or (source and not re.fullmatch(r'0x[0-9a-fA-F]{40}',source)) or (tx and not re.fullmatch(r'0x[0-9a-fA-F]{64}',tx)):raise ValueError('Invalid follow notification')
        key='follow:'+chain+':'+contract.lower()+':'+reason+':'+(wallet.lower() or 'project')
        title='MintGo：16钱包跟随通知测试' if reason=='configuration_test' else 'MintGo：跟随 Mint 未执行提醒'
        name=body.get('projectName','')
        name=unicodedata.normalize('NFKC',name) if isinstance(name,str) else ''
        name=' '.join(''.join(' ' if unicodedata.category(c) in ('Cc','Cf','Zl','Zp') else c for c in name).split())[:80] or '名称未知'
        text=(f'项目：{name}\n' if int(contract,16)!=0 else '')+f'链：{chain}\nNFT 合约：{contract}\n原因：{FOLLOW_REASONS[reason]}'
        if source:text+=f'\n目标钱包：{source}'
        if tx:text+=f'\n目标 Mint 交易：{tx}'
        if wallet:text+=f'\n本地钱包：{wallet}'
        text+='\n跟随规则：仅免费、每钱包每链本次总 Gas≤1美元；不要求30人或合约限每钱包1个。'
    else:
        wallets=body.get('wallets',[])
        if body.get('reviewed') is not True or body.get('free') is not True or body.get('walletLimit')!=1 or body.get('confirmedMinters',0)<30 or not wallets or len(wallets)>100 or any(not re.fullmatch(r'0x[0-9a-fA-F]{40}',w) for w in wallets):raise ValueError('Unverified holder qualification')
        gate=body.get('gateToken','')
        if not re.fullmatch(r'0x[0-9a-fA-F]{40}',gate):raise ValueError('Invalid gate token')
        key=chain+':holder:'+contract.lower()+':'+gate.lower()+':'+','.join(sorted(w.lower() for w in wallets))
        title='MintGo：持币 Mint 资格提醒'
        text=f'链：{chain}\nNFT 合约：{contract}\n要求持有：{gate}\n符合条件的钱包数：{len(wallets)}\n已核对免费、30人门槛、单钱包限1及Gas预算。\n仅资格提醒，不自动购买代币或发起交易。'
    with LOCK:
        state=json.loads(STATE.read_text()) if STATE.exists() else {}
        if key in state:
            previous=state[key]
            if body['type']!='follow_mint_blocked' or previous['state']=='provider_accepted':return {'accepted':True,'duplicate':True,'state':previous['state']}
            if time.time()-previous.get('at',0)<60:return {'accepted':False,'state':'retry_pending'}
        if not wechat_push.settings().get('enabled'):return {'accepted':False,'state':'push_disabled'}
        if time.time()-max((v.get('at',0) for v in state.values()),default=0)<4:return {'accepted':False,'state':'cooldown'}
        state[key]={'at':time.time(),'state':'sending_no_automatic_retry'}
        temp=STATE.with_suffix('.tmp');temp.write_text(json.dumps(state),encoding='utf-8');temp.replace(STATE)
        try:wechat_push.send(title,text);state[key]['state']='provider_accepted'
        except Exception:state[key]['state']='delivery_unknown_retry_pending' if body['type']=='follow_mint_blocked' else 'delivery_unknown_no_automatic_retry'
        temp.write_text(json.dumps(state),encoding='utf-8');temp.replace(STATE)
        return {'accepted':body['type']!='follow_mint_blocked' or state[key]['state']=='provider_accepted','state':state[key]['state']}
