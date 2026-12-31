from urllib.parse import urlsplit
from datetime import datetime, timedelta, timezone
"""Authenticated MintGo notification relay; no wallet secrets or trading code."""
import json,re,time,threading,unicodedata
from runtime_paths import STATE_ROOT
import wechat_push
LOCK=threading.Lock()
STATE=STATE_ROOT/'mintgo-notifications.json'
CHAINS={'ethereum','base','elysium','robinhood','bsc','ink'}
# User-supplied display notes. Formatting only: no RPC calls or trading rules.
FOLLOW_WALLET_LABELS={
    '0x1db3c6a2ea9fd77e533564f1834b30a382d6a924':'罗伯特',
    '0x62b8ef8a769c8bc785a147f364ae3b2d117cb895':'罗伯特',
}
def payment_text(amount,symbol,decimals=18,positive=True):
    if not isinstance(amount,str) or not re.fullmatch(r'[0-9]{1,78}',amount) or symbol not in ('WBNB','WETH','WHYPE','BNB','ETH','HYPE','USDG') or type(decimals) is not int or not 0<=decimals<=36 or (positive and int(amount)<=0):raise ValueError('Invalid sale payment')
    whole,fraction=divmod(int(amount),10**decimals)
    return str(whole)+(('.'+str(fraction).zfill(decimals).rstrip('0')) if fraction else '')+' '+symbol
FOLLOW_REASONS={
    'wallet_pending_timeout':'钱包交易通道已阻塞超过5分钟，程序正在后台核对回执和nonce',
    'execution_rpc_unavailable':'执行所需RPC读取失败，未完成检查；不能据此认定白名单或收费限制',
    'execution_fee_quote_expired':'执行排队期间Gas报价过期，已停止使用旧报价提交',
    'execution_not_broadcast':'签名失败或签名前后报价过期；已记录未广播，等待链上nonce对账',
    'execution_unclassified':'程序执行异常尚未分类；需查持久化执行日志，不能据此认定资格不足',
    'fallback_calldata_suffix_unrecognized':'调用尾部有无法确认的附加数据，未当作备注删除；需要核对是否为证明、签名或转发参数',
    'fallback_memo_changes_execution':'带备注与去备注的模拟结果不一致，无法确认备注无实际作用，未签名',
    'fallback_memo_state_changed':'双模拟期间区块状态变化，本次结果作废，未按不一致状态提交',
    'fallback_noabi_schema_unknown':'缺少已验证ABI，且入口不在已开放的受限简单Mint格式内；无法确认参数含义',
    'fallback_noabi_encoding_ambiguous':'无ABI调用的参数长度与允许格式不一致，可能包含动态数据或证明，未签名',
    'fallback_noabi_dispatch_unverified':'未能在当前运行代码中识别对应Mint入口的明确分派，不能只凭selector尝试',
    'fallback_noabi_quantity_mismatch':'调用参数中的数量与目标实际收到的NFT数量不一致，未按数量参数盲目复制',
    'free_phase_ended':'合约明确回退：免费阶段已结束（free phase over），本次未提交',
    'fallback_source_expired':"目标交易已超过允许跟打的时效，未重新追打旧项目",
    'fallback_source_not_free_or_direct':"目标交易不是已核实的零金额直接Mint调用，不能自动复制",
    'fallback_dangerous_selector':"入口属于授权或资产转移等危险调用，自动兜底已拒绝",
    'fallback_quantity_over_policy':"目标Mint数量超出自动跟随每次1至10个的现有规则",
    'fallback_dynamic_or_invalid_calldata':"调用数据长度或编码异常，无法作为静态参数模板",
    'fallback_dynamic_or_proof_parameters':"参数包含动态数据、证明、签名相关字段或不支持类型，不能复制使用",
    'fallback_abi_entry_missing':"已核实ABI中没有找到唯一匹配入口，无法确认参数含义",
    'fallback_unsupported_function':"入口不是允许自动尝试的简单Mint或Claim函数",
    'fallback_noncanonical_calldata':"交易参数无法按已核实ABI完整重编码，拒绝猜测参数结构",
    'fallback_ambiguous_source_address':"目标钱包地址所在参数含义不明，不能盲目替换",
    'fallback_verified_abi_unavailable':"参数结构核验服务暂不可用，尚未进入钱包模拟",
    'fallback_verified_abi_missing':"尚未取得与链上代码匹配的已验证ABI，无法安全识别参数",
    'fallback_verified_abi_too_large':"已验证ABI响应超出安全读取限制，需要进一步审核",
    'fallback_verified_abi_mismatch':"ABI来源与当前链、合约或运行代码不一致，未执行",
    'fallback_proxy_or_mutable_code':"检测到代理、可变执行代码或无法排除的委托调用，需要专项适配",
    'fallback_rpc_or_evidence_unavailable':"自动兜底读取链上证据失败，尚未进入签名",
    'fallback_signature_mismatch':"本地签名结果与已模拟交易不一致，已停止广播",
    'gas_abnormal':'预计 Gas 明显高于同链、近期同类 Mint 的正常参考，未提交交易',
    'over_mint_cost_cap':'NFT 本身单价达到或超过 0.05 美元上限（不含 Gas）',
    'legacy_combined_cost_limit':'历史费用限额检查未通过；记录缺少费用拆分标记，不能据此判定NFT收费',
    'fee_recipient_not_allowed':'手续费接收地址未获项目允许，未提交交易；此原因不代表项目收费',
    'incorrect_payment':'交易支付金额与合约要求不一致，未提交交易',
    'wallet_mint_limit':'该钱包的合约铸造上限已到',
    'mint_sold_out':'合约回退：当前可铸供应量不足',
    'payer_not_allowed':'付款钱包未获合约允许',
    'invalid_mint_proof':'合约要求的资格证明未通过',
    'transaction_reverted':'交易已广播并在链上回滚，没有领到NFT；失败交易仍消耗Gas，具体合约错误需交易追踪确认',
    'execution_record_requires_review':'执行记录需要核对；若仅预留且无交易哈希，不能算作已广播，更不能算作到账',
    'supply_exhausted':'已核对项目供应量达到上限，目前没有可领名额',
    'free_slots_busy':'当前免费名额或可用槽位暂时不足，未签名；后续扫描会重新检查',
    'price_feed_unavailable':'原生币美元报价暂不可用或已过期；为保持累计1美元Gas上限暂停执行，报价恢复后继续',
    'simulation_service_unavailable':'只读交易模拟节点暂不可用，未签名，恢复后继续',
    'unsafe_free_mint':'模拟出现额外资产动作、非预期NFT或未识别事件，未签名，需要进一步审核',
    'contract_code_changed':'合约当前运行代码与已审核版本不一致，未签名，等待重新审核',
    'reservation_capacity_full':'该合约必须先 reserve 预约，再 mint。已铸造数量与已预约数量之和已达供应上限，当前无法新预约；本地钱包无有效预约，直接 mint 会回退。本次未执行预约或 Mint。',
    'configuration_test':'目标钱包跟随提醒接口测试。实际自动运行状态以云端服务为准。',
    'unsupported_contract_needs_review':'已发现目标钱包 Mint，但该合约入口尚未适配，暂未执行自动跟随；这不代表已确认收费或存在资格限制',
    'paid_mint':'当前 Mint 需要支付费用',
    'free_price_unverified':'无法确认当前 Mint 免费',
    'holder_or_allowlist_required':'目标交易走资格入口，未确认我们的钱包符合条件',
    'free_batch_exceeds_allowed_quantity':'合约规定的免费批量超过本次可跟数量，未签名',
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
def follow_diagnosis(reason, body):
    """Only label eligibility when the recorded source entry supports it."""
    if reason.startswith('fallback_'):
        action='优先查看自动兜底审核记录；不代表没有白名单'
        if 'abi' in reason:action='先查合约是否公开验证ABI；参数结构核实后程序才能安全模拟'
        if 'proof' in reason or 'dynamic' in reason:action='先查本钱包的签名或证明及官网领取入口；动态参数需要专项适配'
        if 'proxy' in reason:action='先审核代理实现和升级规则，不能仅按selector放行'
        if reason.startswith('fallback_noabi_'):action='简单Mint的免ABI通道已开放；这笔未满足受限规则，先核对调用参数和运行代码，再补适配'
        if reason in ('fallback_calldata_suffix_unrecognized','fallback_memo_changes_execution'):action='先核对尾部数据用途；仅文本备注且双模拟结果一致时才自动剥离'
        if reason=='fallback_memo_state_changed':action='优先重新读取同一区块状态完成模拟；不是白名单问题'
        return '\n原因分类：自动兜底未放行\n具体原因：'+FOLLOW_REASONS[reason]+'\n先查什么：'+action
    if reason=='holder_or_allowlist_required':
        entry=body.get('sourceMintEntry');entry=entry if isinstance(entry,str) else None
        detail={
            'signed':('需要本钱包专属签名','目标走签名入口；目前未取得我们钱包的有效签名。签名资格不等于已确认白名单','先查项目官网的签名领取资格；目标钱包的签名不能复制使用'),
            'allowlist':('需要白名单证明','目标走白名单入口；目前没有我们钱包的有效白名单证明，尚不能判定全部钱包没有资格','先在项目官网逐钱包查白名单并获取证明'),
            'token_gated':('需要持币资格','目标走持币入口；尚未确认我们钱包满足所需NFT或代币条件','先查项目要求的持仓及对应钱包余额；不要因此盲目购买')
        }.get(entry)
        if detail is None:detail=('资格条件待查','已识别资格入口，但现有记录不能区分白名单、签名或持币','先查项目领取条件；程序需继续核对具体入口')
    else:
        detail={
            'unsupported_contract_needs_review':('程序入口未适配','尚未匹配已审核的合约模板；没有证据认定需要白名单','优先排查程序适配和自动审核报告'),
            'mint_not_active':('公开Mint时间不满足','公开Mint尚未开始或已结束；当前记录未区分两者','先查官网公开Mint开始和结束时间；目标可能走另一资格阶段'),
            'invalid_mint_proof':('资格证明校验失败','合约拒绝资格证明；仅凭此错误不能区分白名单证明或专属签名','先查本钱包的白名单证明或签名是否有效、过期或已使用'),
            'payer_not_allowed':('付款地址不被允许','合约拒绝当前付款钱包；不能直接认定没有白名单','先查项目允许的付款地址及钱包资格规则'),
            'simulation_failed':('模拟失败，具体原因待查','现有记录没有可确认的合约错误，不能据此认定白名单限制','优先排查RPC模拟和合约revert，暂不要按白名单问题处理'),
            'free_price_unverified':('免费价格未核实','当前价格读取或核对未完成；不代表已确认收费','优先查当前Mint阶段价格及程序读取结果'),
            'paid_mint':('当前阶段收费',FOLLOW_REASONS['paid_mint'],'先查官网是否另有免费阶段或本钱包免费额度'),
            'gas_abnormal':('Gas明显异常',FOLLOW_REASONS['gas_abnormal'],'先比较下方预估、正常参考和倍数，等待恢复或排查异常消耗'),
            'fee_recipient_not_allowed':('手续费接收地址不匹配',FOLLOW_REASONS['fee_recipient_not_allowed'],'优先排查程序使用的feeRecipient与项目允许列表'),
            'incorrect_payment':('支付金额不匹配',FOLLOW_REASONS['incorrect_payment'],'先核对当前价格、数量与程序value参数'),
            'mint_sold_out':('当前供应不足',FOLLOW_REASONS['mint_sold_out'],'先查总供应和当前阶段名额是否已满'),
            'supply_exhausted':('已满额',FOLLOW_REASONS['supply_exhausted'],'当前无可领名额，无需先查白名单'),
            'free_slots_busy':('当前免费名额不足',FOLLOW_REASONS['free_slots_busy'],'先查名额开放规则；程序后续扫描重新检查'),
            'wallet_mint_limit':('钱包额度已用完',FOLLOW_REASONS['wallet_mint_limit'],'先查该钱包已Mint数量与阶段上限'),
            'insufficient_gas_balance':('Gas余额不足',FOLLOW_REASONS['insufficient_gas_balance'],'先查对应链原生币余额'),
            'wallet_pending_timeout':('钱包交易通道超时',FOLLOW_REASONS['wallet_pending_timeout'],'后台自动对账；核对完成后恢复该钱包的新项目跟打'),
            'wallet_pending_or_requires_review':('钱包交易记录待核对',FOLLOW_REASONS['wallet_pending_or_requires_review'],'优先核对交易回执及nonce；不要直接重复Mint'),
            'transaction_reverted':('链上交易已回滚',FOLLOW_REASONS['transaction_reverted'],'优先追踪失败交易的合约错误'),
        }.get(reason)
        if detail is None:
            actions={
                'monitor_rpc_unavailable':'优先排查RPC连接，恢复后继续',
                'simulation_service_unavailable':'优先排查模拟服务连接，恢复后继续',
                'source_verification_failed':'优先核对目标交易回执、确认数及RPC结果',
                'unsafe_free_mint':'优先查看资产安全审核报告，不能跳过检查',
                'contract_code_changed':'优先重新审核当前合约代码',
                'over_gas_budget':'先查本钱包本链累计Gas预算；不是白名单问题',
                'wallet_gas_budget_exhausted':'先查本钱包本链累计Gas预算；不是白名单问题',
                'over_mint_cost_cap':'先查NFT本身单价；此限制不包含Gas',
                'price_feed_unavailable':'优先排查原生币美元报价服务',
                'wallet_already_minted':'先查本钱包已有Mint回执，无需重复领取',
            }
            detail=('执行检查未通过',FOLLOW_REASONS[reason],actions.get(reason,'优先核对程序记录与项目当前规则；原因未核实前不要重复提交'))
    return '\n原因分类：'+detail[0]+'\n具体原因：'+detail[1]+'\n先查什么：'+detail[2]

def follow_details(body, chain):
    source=body.get('sourceWallet')
    if not isinstance(source,str) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',source):
        return ''
    parts=[]
    official=body.get('officialMintPage')
    project=body.get('collectionProjectPage')
    page=official or project
    if isinstance(page,str) and len(page)<=300 and not any(c.isspace() or ord(c)<32 for c in page):
        try:
            parsed=urlsplit(page)
            if parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password:
                parts.append(('官方 Mint 页面：' if official else '项目链接（合集元数据）：')+page)
        except ValueError:
            pass
    minted=body.get('sourceMintedAt')
    now=int(time.time())
    if type(minted) is int and 0<minted<=now:
        when=datetime.fromtimestamp(minted,timezone(timedelta(hours=8)))
        elapsed=now-minted
        age=f'{elapsed//3600} 小时 {elapsed%3600//60} 分钟' if elapsed>=3600 else f'{elapsed//60} 分 {elapsed%60} 秒' if elapsed>=60 else f'{elapsed} 秒'
        parts.append(f'目标 Mint 时间：{when:%Y-%m-%d %H:%M:%S}（北京时间，距推送 {age}）')
        observed=body.get('sourceObservedAt')
        if type(observed) in (int,float) and minted*1000<=observed<=now*1000:
            parts.append(f'发现延迟：{(observed-minted*1000)/1000:.1f} 秒')

    quantity,received=body.get('sourceMintQuantity'),body.get('sourceWalletMintQuantity')
    if all(isinstance(v,str) and re.fullmatch(r'[0-9]{1,78}',v) for v in (quantity,received)):
        if quantity==received:
            parts.append(f'目标钱包本笔 Mint：{received} 个')
        else:
            parts.append(f'本笔共铸造 {quantity} 个，目标钱包收到 {received} 个')
    entry=body.get('sourceMintEntry')
    labels={'public':'SeaDrop 公开 Mint','signed':'SeaDrop 签名 Mint','allowlist':'SeaDrop 白名单 Mint','token_gated':'SeaDrop 持币 Mint'}
    if isinstance(entry,str) and entry in labels:
        parts.append(f'目标入口：{labels[entry]}')
    native_value=body.get('sourceMintValueWei')
    if isinstance(native_value,str) and re.fullmatch(r'[0-9]{1,78}',native_value):
        symbol={'bsc':'BNB','elysium':'HYPE'}.get(chain,'ETH')
        parts.append(f'目标交易附带金额：{payment_text(native_value,symbol,18,False)}')
    label=FOLLOW_WALLET_LABELS.get(source.lower())
    parts.append(f'目标钱包：{label}（{source}）' if label else f'目标钱包：{source}')
    return '\n'+'\n'.join(parts)

def free_terms_text(body):
    terms=body.get('freeTerms')
    if terms is None:return ''
    if not isinstance(terms,dict) or terms.get('priceWei')!='0' or terms.get('walletLimit')!=1 or terms.get('sharedSlots') is not True:raise ValueError('Invalid free terms')
    for key in ('openEach','secondsEach','openNow','minted','maxSupply'):
        if type(terms.get(key)) is not int or not 0<=terms[key]<=1000000000:raise ValueError('Invalid free terms count')
    if terms['secondsEach']<1 or terms['maxSupply']<1 or terms['minted']>terms['maxSupply'] or type(terms.get('soldOut')) is not bool or terms['soldOut']!=(terms['minted']==terms['maxSupply']):raise ValueError('Inconsistent free terms')
    text=f"\n免费条件：每钱包限领1个，NFT价格为0，Gas另计\n名额规则：全网每{terms['secondsEach']}秒开放{terms['openEach']}个公共名额，需要竞争；不是每个钱包随时可领"
    text+=f"\n当前供应：{terms['minted']}/{terms['maxSupply']}；"+('已满额，没有可领名额' if terms['soldOut'] else f"当前开放{terms['openNow']}个名额")
    return text

def gas_comparison_text(body):
    info=body.get('gasComparison')
    if info is None:return ''
    if not isinstance(info,dict):raise ValueError('Invalid gas comparison')
    def number(key):
        value=info.get(key)
        if not isinstance(value,str) or not re.fullmatch(r'[0-9]{1,30}',value):raise ValueError('Invalid gas comparison amount')
        return int(value)
    def money(value):
        whole,part=divmod(value,1000000)
        return str(whole)+(('.'+str(part).zfill(6).rstrip('0')) if part else '')+'U'
    quoted,normal,ratio=number('quotedMaxMicroUsd'),number('normalMaxMicroUsd'),number('ratioBasisPoints')
    if normal<=0 or type(info.get('quantity')) is not int or not 1<=info['quantity']<=100 or type(info.get('multiplier')) is not int or not 2<=info['multiplier']<=20 or type(info.get('sampleCount')) is not int or not 1<=info['sampleCount']<=512 or info.get('windowMs')!=900000:raise ValueError('Invalid gas comparison reference')
    whole,part=divmod(ratio,10000);relative=str(whole)+(('.'+str(part).zfill(4).rstrip('0')) if part else '')
    adjusted='；数量差异已作保守换算' if info.get('quantityAdjusted') is True else ''
    return f"\nGas预计上界：{money(quoted)}\n同链近15分钟同类Mint参考上界：{money(normal)}（本次{info['quantity']}个{adjusted}）\n相对参考：{relative}倍；拦截阈值：超过{info['multiplier']}倍"

def accept(body,dry_run=False):
    if not isinstance(body,dict) or body.get('type') not in ('mint_confirmed','sale_confirmed','mint_summary','manual_mint_summary','sale_summary','holder_eligible','follow_mint_blocked'):raise ValueError('Invalid notification type')
    chain=body.get('chain');contract=body.get('contract','')
    if chain not in CHAINS or not re.fullmatch(r'0x[0-9a-fA-F]{40}',contract):raise ValueError('Invalid chain or contract')
    if not isinstance(body.get('observedAt'),(int,float)) or not 0<=time.time()-body['observedAt']<=300:raise ValueError('Stale notification')
    if body['type'] in ('mint_summary','manual_mint_summary','sale_summary'):
        sale=body['type']=='sale_summary';manual=body['type']=='manual_mint_summary';key=chain+(':sale-summary:' if sale else ':manual-mint-summary:' if manual else ':mint-summary:')+contract.lower()
        name=body.get('projectName','');name=unicodedata.normalize('NFKC',name) if isinstance(name,str) else ''
        name=' '.join(''.join(' ' if unicodedata.category(c) in ('Cc','Cf','Zl','Zp') else c for c in name).split())[:80] or '名称未知'
        ids=body.get('tokenIds',[]);hashes=body.get('transactionHashes',[])
        if not isinstance(ids,list) or len(ids)>100 or any(not isinstance(t,str) or not re.fullmatch(r'[0-9]{1,78}',t) for t in ids):raise ValueError('Invalid summary NFT identifiers')
        if not isinstance(hashes,list) or len(hashes)>10 or any(not isinstance(t,str) or not re.fullmatch(r'0x[0-9a-fA-F]{64}',t) for t in hashes):raise ValueError('Invalid summary hashes')
        def count(field):
            value=body.get(field,0)
            if type(value) is not int or not 0<=value<=1000000:raise ValueError('Invalid summary count')
            return value
        title='MintGo：卖出结果汇总' if sale else 'MintGo：Mint 结果汇总'
        details=follow_details(body,chain) if not sale else ''
        text=f'项目：{name}{details}\n链：{chain}\nNFT 合约：{contract}'
        if sale:
            sold=count('soldQuantity');failed=count('failedTransactions');remaining=count('remainingQuantity');pending=count('pendingTransactions')
            amount=body.get('netPaymentWei','');symbol=body.get('paymentSymbol','')
            value=payment_text(amount,symbol,body.get('paymentDecimals',18),bool(sold))
            payments=body.get('payments')
            if payments is not None:
                if not isinstance(payments,list) or not 1<=len(payments)<=8 or any(not isinstance(p,dict) for p in payments):raise ValueError('Invalid summary payments')
                if payments[0].get('amount')!=amount or payments[0].get('symbol')!=symbol or payments[0].get('decimals')!=body.get('paymentDecimals',18):raise ValueError('Inconsistent summary payments')
                value=' + '.join(payment_text(p.get('amount'),p.get('symbol'),p.get('decimals'),bool(sold)) for p in payments)
            text+=f'\n已卖出：{sold} 个\n失败：{failed} 笔\n待卖：{remaining} 个'
            if pending:text+=f'\n待确认或核对：{pending} 笔'
            text+=f'\n合计到账：{value}（已扣市场费用，未扣 Gas）'
        else:
            total=count('totalWallets');success=count('successWallets');failed=count('failedWallets');pending=count('pendingWallets');quantity=count('mintedQuantity');review=count('needsReviewWallets')
            if not 1<=total<=100 or success+failed+pending+review!=total or quantity<success:raise ValueError('Inconsistent wallet summary')
            title=f'MintGo：{"免费领取" if manual else "Mint"}结果（{success}/{total}个钱包已到账）'
            text+=f'\n我方结果：已确认到账 {quantity} 个 NFT；{success}/{total} 个钱包成功'
            text+=f'\n{total} 个钱包：成功 {success} 个，失败或未执行 {failed} 个'
            if pending:text+=f'，待确认或核对 {pending} 个'
            if review:text+=f'\n程序记录待核对：{review} 个钱包（不计成功、不计链上待确认）'
            unbroadcast=count('unbroadcastReviewWallets')
            if unbroadcast>review:raise ValueError('Invalid unbroadcast review count')
            if unbroadcast:text+=f'\n仅预留、无交易哈希：{unbroadcast} 个钱包；未记录广播，需要核对程序中断原因'
            text+=f'\n合计成功 Mint：{quantity} 个 NFT'
            reverted=count('revertedWallets');not_executed=count('notExecutedWallets')
            if reverted or not_executed:text+=f'\n未成功明细：链上失败 {reverted} 个钱包，未执行 {not_executed} 个钱包'
            if reverted:text+=f'\n已提交但回滚：{reverted} 个钱包；没有到账，失败Gas已消耗'
            if not_executed:text+=f'\n尚未执行：{not_executed} 个钱包；不算作链上失败'
            if 'submittedWallets' in body:
                submitted=count('submittedWallets')
                if submitted>total:raise ValueError('Invalid submitted wallet count')
                text+=f'\n已广播交易的钱包：{submitted}/{total}'
            text+=free_terms_text(body)
            reasons=body.get('reasons',[])
            if not isinstance(reasons,list) or len(reasons)>3 or any(r not in FOLLOW_REASONS for r in reasons):raise ValueError('Invalid summary reasons')
            if reasons:
                text+='\n失败或未完成原因：'+'；'.join(FOLLOW_REASONS[r] for r in reasons)
                for reason in reasons:text+=follow_diagnosis(reason,body)
            details=body.get('revertDetails',[])
            if not isinstance(details,list) or len(details)>3 or any(not isinstance(v,str) or len(v)>240 for v in details):raise ValueError('Invalid revert details')
            for detail in details:text+='\n合约回退：'+' '.join(''.join(' ' if unicodedata.category(c) in ('Cc','Cf','Zl','Zp') else c for c in unicodedata.normalize('NFKC',detail)).split())
        if ids:text+='\nNFT 编号：'+', '.join(ids[:20])+(' 等' if len(ids)>20 else '')
        if hashes:text+='\n成功交易：'+'\n'.join(hashes)
        text+='\n同项目本类结果仅汇总提醒一次。'
    elif body['type'] in ('mint_confirmed','sale_confirmed'):
        tx=body.get('transactionHash','');wallet=body.get('wallet','');token=body.get('tokenId','')
        if not re.fullmatch(r'0x[0-9a-fA-F]{64}',tx) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',wallet) or not re.fullmatch(r'[0-9]{1,78}',token):raise ValueError('Invalid confirmed transaction')
        sale=body['type']=='sale_confirmed';op='sale' if sale else 'mint'
        key=chain+':'+op+':'+tx.lower()
        title='MintGo：NFT 卖出已确认' if sale else 'MintGo：NFT Mint 已确认'
        name=body.get('projectName','')
        name=unicodedata.normalize('NFKC',name) if isinstance(name,str) else ''
        name=' '.join(''.join(' ' if unicodedata.category(c) in ('Cc','Cf','Zl','Zp') else c for c in name).split())[:80] or '名称未知'
        ids=[token] if sale else body.get('tokenIds',[token])
        if not isinstance(ids,list) or not 1<=len(ids)<=100 or any(not isinstance(t,str) or not re.fullmatch(r'[0-9]{1,78}',t) for t in ids) or len(set(ids))!=len(ids) or token not in ids:raise ValueError('Invalid NFT identifiers')
        text=f'项目：{name}\n链：{chain}\nNFT 合约：{contract}\n数量：{len(ids)}\n编号：{", ".join(ids)}\n钱包：{wallet}\n交易：{tx}'
        if sale:
            amount=body.get('netPaymentWei','');symbol=body.get('paymentSymbol','')
            value=payment_text(amount,symbol,body.get('paymentDecimals',18))
            text+=f'\n到账：{value}（已扣市场费用，未扣 Gas）\n已核对卖出回执、NFT 转出和到账。'
        else:text+='\n已核对 Mint 回执和确认数；不代表已卖出。'
    elif body['type']=='follow_mint_blocked':
        reason=body.get('reason');wallet=body.get('wallet','');source=body.get('sourceWallet','');tx=body.get('sourceTransactionHash','')
        if reason not in FOLLOW_REASONS or (wallet and not re.fullmatch(r'0x[0-9a-fA-F]{40}',wallet)) or (source and not re.fullmatch(r'0x[0-9a-fA-F]{40}',source)) or (tx and not re.fullmatch(r'0x[0-9a-fA-F]{64}',tx)):raise ValueError('Invalid follow notification')
        key='follow:'+chain+':'+contract.lower()+':'+reason+':'+(wallet.lower() or 'project')
        tracking=body.get('followStatusPending') is True
        if tracking:key+=':discovery'
        uncertain=reason in ('wallet_pending_timeout','execution_failed','wallet_pending_or_requires_review','monitor_rpc_unavailable','chain_not_caught_up')
        title='MintGo：目标钱包跟随通知测试' if reason=='configuration_test' else 'MintGo：发现目标钱包 Mint（我方结果待确认）' if tracking else 'MintGo：跟随状态待核对' if uncertain else 'MintGo：尚未提交 Mint'
        name=body.get('projectName','')
        name=unicodedata.normalize('NFKC',name) if isinstance(name,str) else ''
        name=' '.join(''.join(' ' if unicodedata.category(c) in ('Cc','Cf','Zl','Zp') else c for c in name).split())[:80] or '名称未知'
        details=follow_details(body,chain)
        text=(f'项目：{name}{details}\n' if int(contract,16)!=0 else '')+f'链：{chain}\nNFT 合约：{contract}'
        text+='\n我方状态：仅发现目标交易，跟打结果待确认；没有已核实的到账结果' if tracking else '\n我方状态：提交情况或回执仍待核对，不能视为已领取成功' if uncertain else '\n我方状态：本次未通过执行检查，尚未提交Mint交易'
        if not tracking:text+=f'\n原因：{FOLLOW_REASONS[reason]}'
        if not tracking:text+=follow_diagnosis(reason,body)
        detail=body.get('revertDetail')
        if not tracking and isinstance(detail,str) and len(detail)<=240:text+='\n合约回退：'+' '.join(''.join(' ' if unicodedata.category(c) in ('Cc','Cf','Zl','Zp') else c for c in unicodedata.normalize('NFKC',detail)).split())
        revert_data=body.get('revertData')
        if not tracking and isinstance(revert_data,str) and re.fullmatch(r'0x[0-9a-fA-F]{8,138}',revert_data):text+='\n合约回退标识：'+revert_data[:10]+'（不能仅凭未知标识判断白名单）'
        if not tracking and reason=='gas_abnormal':text+=gas_comparison_text(body)
        text+=free_terms_text(body)
        if not body.get('freeTerms'):text+='\n领取条件：仍需我方审核与模拟；目标交易金额为0，不等于我方随时有免费名额'
        entry=body.get('sourceMintEntry')
        if not tracking and reason=='holder_or_allowlist_required' and isinstance(entry,str):
            label={'signed':'签名 Mint，需要取得我们钱包自己的有效签名','allowlist':'白名单 Mint，需要我们钱包自己的证明','token_gated':'持币 Mint，需要我们钱包满足持币条件'}.get(entry)
            if label:text+=f'\n资格说明：{label}'
        if 'totalWallets' in body:
            total=body.get('totalWallets');success=body.get('successWallets');failed=body.get('failedWallets')
            pending=body.get('pendingWallets',0)
            if type(total) is not int or not 1<=total<=100 or any(type(v) is not int or v<0 for v in (success,failed,pending)) or success+failed+pending!=total:raise ValueError('Invalid blocked summary')
            if not body.get('walletResults') and (success!=0 or failed!=total):raise ValueError('Invalid blocked summary')
            if body.get('walletResults'):
                text+=f'\n{total} 个钱包：成功 {success} 个，待确认 {pending} 个，未完成 {failed} 个'
            elif uncertain:
                text+=f'\n{total} 个钱包：已确认到账0个钱包；其余{total}个提交或回执状态待核对'
            else:
                text+=f'\n{total} 个钱包：成功 0 个，本次未执行 {failed} 个（不是链上失败）'

        if wallet:text+=f'\n本地钱包：{wallet}'
        text+='\n执行条件：以钱包资格、当前价格、交易模拟和Gas预算复核为准；推送不代表已提交或已到账。'
    else:
        wallets=body.get('wallets',[])
        if body.get('reviewed') is not True or body.get('free') is not True or body.get('walletLimit')!=1 or body.get('confirmedMinters',0)<30 or not wallets or len(wallets)>100 or any(not re.fullmatch(r'0x[0-9a-fA-F]{40}',w) for w in wallets):raise ValueError('Unverified holder qualification')
        gate=body.get('gateToken','')
        if not re.fullmatch(r'0x[0-9a-fA-F]{40}',gate):raise ValueError('Invalid gate token')
        key=chain+':holder:'+contract.lower()+':'+gate.lower()+':'+','.join(sorted(w.lower() for w in wallets))
        title='MintGo：持币 Mint 资格提醒'
        text=f'链：{chain}\nNFT 合约：{contract}\n要求持有：{gate}\n符合条件的钱包数：{len(wallets)}\n已核对免费、30人门槛、单钱包限1及Gas预算。\n仅资格提醒，不自动购买代币或发起交易。'
    wallet_results=body.get('walletResults')
    if wallet_results is not None:
        if not isinstance(wallet_results,list) or not 1<=len(wallet_results)<=10:raise ValueError('Invalid wallet results')
        seen=set()
        labels={'confirmed':'已到账','pending':'待确认或对账','reverted':'链上回滚','not_submitted':'未提交'}
        for row in wallet_results:
            if not isinstance(row,dict) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',row.get('wallet','')) or row.get('status') not in labels:raise ValueError('Invalid wallet result')
            address=row['wallet'].lower()
            if address in seen:raise ValueError('Duplicate wallet result')
            seen.add(address)
            reason=row.get('reason')
            if reason is not None and reason not in FOLLOW_REASONS:raise ValueError('Invalid wallet reason')
            tx=row.get('transactionHash')
            if tx is not None and not re.fullmatch(r'0x[0-9a-fA-F]{64}',tx):raise ValueError('Invalid wallet transaction')
            if row['status']=='confirmed' and not tx:raise ValueError('Missing confirmed transaction')
            text+='\n钱包 '+address[:8]+'…'+address[-6:]+'：'+labels[row['status']]
            if reason:text+='，'+FOLLOW_REASONS[reason]
            if row['status']=='confirmed':
                quantity=row.get('quantity')
                if type(quantity) is not int or not 1<=quantity<=100:raise ValueError('Invalid wallet quantity')
                text+=f'，{quantity} 个'
        if 'totalWallets' in body and body['totalWallets']!=len(wallet_results):raise ValueError('Wallet total mismatch')
        if 'successWallets' in body and body['successWallets']!=sum(r['status']=='confirmed' for r in wallet_results):raise ValueError('Wallet success mismatch')
        if 'pendingWallets' in body and body['pendingWallets']!=sum(r['status']=='pending' for r in wallet_results):raise ValueError('Wallet pending mismatch')
    checked=datetime.fromtimestamp(body['observedAt'],timezone(timedelta(hours=8)))
    text+=f'\n本次通知核对时间：{checked:%Y-%m-%d %H:%M:%S}（北京时间）'
    if dry_run:return {'preview':True,'formatVersion':3,'title':title,'content':text}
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
