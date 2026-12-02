"""Authenticated MintGo notification relay; no wallet secrets or trading code."""
import json,re,time,threading
from runtime_paths import STATE_ROOT
import wechat_push
LOCK=threading.Lock()
STATE=STATE_ROOT/'mintgo-notifications.json'
CHAINS={'ethereum','base','elysium','robinhood'}
def accept(body):
    if not isinstance(body,dict) or body.get('type') not in ('mint_confirmed','holder_eligible'):raise ValueError('Invalid notification type')
    chain=body.get('chain');contract=body.get('contract','')
    if chain not in CHAINS or not re.fullmatch(r'0x[0-9a-fA-F]{40}',contract):raise ValueError('Invalid chain or contract')
    if not isinstance(body.get('observedAt'),(int,float)) or not 0<=time.time()-body['observedAt']<=300:raise ValueError('Stale notification')
    if body['type']=='mint_confirmed':
        tx=body.get('transactionHash','');wallet=body.get('wallet','');token=body.get('tokenId','')
        if not re.fullmatch(r'0x[0-9a-fA-F]{64}',tx) or not re.fullmatch(r'0x[0-9a-fA-F]{40}',wallet) or not re.fullmatch(r'[0-9]{1,78}',token):raise ValueError('Invalid confirmed mint')
        key=chain+':mint:'+tx.lower()
        title='MintGo：NFT Mint 已确认'
        text=f'链：{chain}\nNFT 合约：{contract}\n编号：{token}\n钱包：{wallet}\n交易：{tx}\n由本地账本核对回执和确认数；不代表已卖出。'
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
        if key in state:return {'accepted':True,'duplicate':True,'state':state[key]['state']}
        if not wechat_push.settings().get('enabled'):return {'accepted':False,'state':'push_disabled'}
        if time.time()-max((v.get('at',0) for v in state.values()),default=0)<4:return {'accepted':False,'state':'cooldown'}
        state[key]={'at':time.time(),'state':'sending_no_automatic_retry'}
        temp=STATE.with_suffix('.tmp');temp.write_text(json.dumps(state),encoding='utf-8');temp.replace(STATE)
        try:wechat_push.send(title,text);state[key]['state']='provider_accepted'
        except Exception:state[key]['state']='delivery_unknown_no_automatic_retry'
        temp.write_text(json.dumps(state),encoding='utf-8');temp.replace(STATE)
        return {'accepted':True,'state':state[key]['state']}
