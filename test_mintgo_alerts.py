import unittest,tempfile,time
from pathlib import Path
from unittest.mock import patch
import mintgo_alerts
class MintGoAlertsTest(unittest.TestCase):
    def test_robert_source_notes_keep_full_address_and_do_not_label_execution_wallet(self):
        for wallet in ('0x1db3c6a2ea9fd77e533564f1834b30a382d6a924','0x62b8ef8a769c8bc785a147f364ae3b2d117cb895'):
            source='0x'+wallet[2:].upper()
            self.assertIn(f'目标钱包：罗伯特（{source}）',mintgo_alerts.follow_details({'sourceWallet':source},'ink'))
        other='0x'+'1'*40
        self.assertEqual(mintgo_alerts.follow_details({'sourceWallet':other,'wallet':next(iter(mintgo_alerts.FOLLOW_WALLET_LABELS))},'ink'),'\n目标钱包：'+other)

    def test_diagnosis_separates_eligibility_from_unknown_program_failures(self):
        cases=[('holder_or_allowlist_required','signed','需要本钱包专属签名'),('holder_or_allowlist_required','allowlist','需要白名单证明'),('holder_or_allowlist_required','token_gated','需要持币资格'),('holder_or_allowlist_required',None,'资格条件待查'),('unsupported_contract_needs_review','allowlist','程序入口未适配'),('simulation_failed','allowlist','模拟失败，具体原因待查'),('mint_not_active','signed','公开Mint时间不满足')]
        for reason,entry,label in cases:
            event=self.event();event.update(type='follow_mint_blocked',reason=reason,sourceMintEntry=entry)
            with self.subTest(reason=reason,entry=entry):
                preview=mintgo_alerts.accept(event,dry_run=True)
                self.assertIn('原因分类：'+label,preview['content']);self.assertIn('具体原因：',preview['content']);self.assertIn('先查什么：',preview['content'])
        self.assertIn('尚不能判定全部钱包没有资格',mintgo_alerts.follow_diagnosis('holder_or_allowlist_required',{'sourceMintEntry':'allowlist'}))
        self.assertIn('现有记录不能区分',mintgo_alerts.follow_diagnosis('holder_or_allowlist_required',{'sourceMintEntry':{}}))

    def test_every_failure_has_a_next_check_and_summaries_keep_eligibility_detail(self):
        for reason in mintgo_alerts.FOLLOW_REASONS:
            self.assertIn('先查什么：',mintgo_alerts.follow_diagnosis(reason,{}))
        event=self.event();event.update(type='mint_summary',totalWallets=10,successWallets=0,failedWallets=10,pendingWallets=0,mintedQuantity=0,tokenIds=[],transactionHashes=[],reasons=['holder_or_allowlist_required'],sourceMintEntry='signed')
        preview=mintgo_alerts.accept(event,dry_run=True)
        self.assertIn('需要本钱包专属签名',preview['content']);self.assertIn('不能复制使用',preview['content'])

    def test_relative_gas_alert_keeps_reference_quantity_and_price_separate(self):
        event=self.event();event.update(type='follow_mint_blocked',reason='gas_abnormal',projectName='Gas Test',gasComparison={'quotedMaxMicroUsd':'500000','normalMaxMicroUsd':'50000','ratioBasisPoints':'100000','multiplier':5,'quantity':1,'sampleCount':3,'quantityAdjusted':False,'windowMs':900000})
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'):
            preview=mintgo_alerts.accept(event,dry_run=True)
            self.assertIn('0.5U',preview['content']);self.assertIn('0.05U',preview['content']);self.assertIn('10倍',preview['content']);self.assertIn('超过5倍',preview['content'])
            event['gasComparison']['normalMaxMicroUsd']='bad'
            with self.assertRaises(ValueError):mintgo_alerts.accept(event,dry_run=True)
    def test_precise_revert_reasons_are_accepted_and_not_mislabelled_as_free_price(self):
        for reason in ('fee_recipient_not_allowed','incorrect_payment','wallet_mint_limit','mint_sold_out','payer_not_allowed','invalid_mint_proof'):
            event=self.event();event.update(type='follow_mint_blocked',reason=reason,projectName='SeaDrop Test')
            with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'):
                result=mintgo_alerts.accept(event,dry_run=True)
                self.assertIn(mintgo_alerts.FOLLOW_REASONS[reason],result['content'])
                self.assertNotIn('无法确认当前 Mint 免费',result['content'])
    def test_manual_preview_distinguishes_reverts_and_unbroadcast_review_without_sending(self):
        event=self.event();event.update(type='manual_mint_summary',chain='ink',projectName='The Holding Company',totalWallets=10,successWallets=0,failedWallets=9,pendingWallets=0,needsReviewWallets=1,revertedWallets=9,notExecutedWallets=0,submittedWallets=9,mintedQuantity=0,tokenIds=[],transactionHashes=[],reasons=['transaction_reverted','execution_record_requires_review','supply_exhausted'],freeTerms={'priceWei':'0','walletLimit':1,'sharedSlots':True,'openEach':1,'secondsEach':3,'openNow':0,'minted':3333,'maxSupply':3333,'soldOut':True})
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'send') as send:
            result=mintgo_alerts.accept(event,dry_run=True);text=result['content']
            self.assertIn('0/10个钱包已到账',result['title']);self.assertIn('已提交但回滚：9',text);self.assertIn('程序记录待核对：1',text);self.assertIn('全网每3秒开放1个公共名额',text);self.assertIn('3333/3333',text);self.assertIn('失败Gas已消耗',text);self.assertIn('本次通知核对时间',text)
            send.assert_not_called();self.assertFalse(mintgo_alerts.STATE.exists())
            with self.assertRaises(ValueError):mintgo_alerts.accept({**event,'needsReviewWallets':0},dry_run=True)
            with self.assertRaises(ValueError):mintgo_alerts.accept({**event,'freeTerms':{**event['freeTerms'],'soldOut':False}},dry_run=True)

    def test_unknown_execution_is_not_reported_as_ten_unsubmitted_wallets(self):
        event=self.event();event.update(type='follow_mint_blocked',reason='execution_failed',totalWallets=10,successWallets=0,failedWallets=10)
        preview=mintgo_alerts.accept(event,dry_run=True)
        self.assertIn('跟随状态待核对',preview['title']);self.assertIn('提交或回执状态待核对',preview['content']);self.assertNotIn('本次未执行10',preview['content'])
        event['reason']='free_slots_busy';preview=mintgo_alerts.accept(event,dry_run=True)
        self.assertIn('尚未提交 Mint',preview['title']);self.assertIn('不是链上失败',preview['content']);self.assertIn('目标交易金额为0，不等于我方随时有免费名额',preview['content'])
    def test_precise_free_mint_reasons_are_accepted_and_rendered(self):
        for reason in ('free_slots_busy','price_feed_unavailable','simulation_service_unavailable','unsafe_free_mint','contract_code_changed'):
            with self.subTest(reason=reason),tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
                event=self.event();event.update(type='follow_mint_blocked',reason=reason,projectName='Slumlords')
                self.assertTrue(mintgo_alerts.accept(event)['accepted'])
                self.assertIn(mintgo_alerts.FOLLOW_REASONS[reason],send.call_args.args[1])

    def test_follow_project_name_is_plain_text_and_optional(self):
        for value,expected in [('Bonebloom','Bonebloom'),('Name\n原因：伪造\u202e','Name 原因:伪造'),(None,'名称未知')]:
            with self.subTest(value=value),tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
                event=self.event();event.update(type='follow_mint_blocked',reason='simulation_failed',projectName=value)
                self.assertTrue(mintgo_alerts.accept(event)['accepted'])
                text=send.call_args.args[1]
                self.assertEqual(text.splitlines()[0],'项目：'+expected)
                self.assertIn('NFT 合约：'+event['contract'],text)
                self.assertIn('原因：'+mintgo_alerts.FOLLOW_REASONS['simulation_failed'],text)
    def test_follow_details_use_block_time_and_show_batch_recipient_counts(self):
        event=self.event()
        event.update(sourceWallet=event['wallet'],sourceTransactionHash=event['transactionHash'],
                     sourceMintedAt=1797757500,sourceMintQuantity='60',sourceWalletMintQuantity='2')
        with patch.object(mintgo_alerts.time,'time',return_value=1797757595):
            text=mintgo_alerts.follow_details(event,'ink')
        self.assertIn('北京时间，距推送 1 分 35 秒',text)
        self.assertIn('本笔共铸造 60 个，目标钱包收到 2 个',text)
        self.assertNotIn('官方 Mint 页面',text)
        event['officialMintPage']='https://octopia.fun/'
        self.assertIn('官方 Mint 页面：https://octopia.fun/',mintgo_alerts.follow_details(event,'ink'))
        self.assertNotIn('目标 Mint 交易',text)
        event.pop('officialMintPage')
        event['collectionProjectPage']='https://example.org/collection'
        self.assertIn('项目链接（合集元数据）：https://example.org/collection',mintgo_alerts.follow_details(event,'ink'))

    def test_follow_blocked_retry_until_provider_accepts(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send',side_effect=[RuntimeError('network'),None]) as send:
            event=self.event();event.update(type='follow_mint_blocked',chain='ink',reason='over_gas_budget');event.pop('transactionHash');event.pop('tokenId')
            self.assertFalse(mintgo_alerts.accept(event)['accepted'])
            state=__import__('json').loads(mintgo_alerts.STATE.read_text());next(iter(state.values()))['at']-=61;mintgo_alerts.STATE.write_text(__import__('json').dumps(state))
            self.assertTrue(mintgo_alerts.accept(event)['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate']);self.assertEqual(send.call_count,2)
    def test_discovery_notice_does_not_claim_execution_failed(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
            event=self.event()
            event.update(type='follow_mint_blocked',reason='execution_failed',followStatusPending=True)
            self.assertTrue(mintgo_alerts.accept(event)['accepted'])
            self.assertIn('发现目标钱包 Mint',send.call_args.args[0])
            self.assertIn('结果待确认',send.call_args.args[1])
            self.assertNotIn('执行未完成',send.call_args.args[1])

    def test_bsc_mint_and_sale_notify_independently_with_actual_token_count(self):
        for sale in (False,True):
            with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
                event=self.event();event.update(chain='bsc',projectName='GEODE',tokenIds=['1','2'])
                if sale:event.update(type='sale_confirmed',paymentSymbol='WBNB',netPaymentWei='1230000000000000')
                result=mintgo_alerts.accept(event);self.assertTrue(result['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate'])
                title,text=send.call_args.args;self.assertIn('GEODE',text);self.assertIn('链：bsc',text)
                if sale:self.assertIn('0.00123 WBNB',text);self.assertIn('卖出',title)
                else:self.assertIn('数量：2',text)
    def test_invalid_sale_amount_rejected_before_push(self):
        event=self.event();event.update(type='sale_confirmed',chain='bsc',paymentSymbol='WBNB',netPaymentWei='-1')
        with patch.object(mintgo_alerts.wechat_push,'send') as send:
            with self.assertRaises(ValueError):mintgo_alerts.accept(event)
            send.assert_not_called()
    def test_one_project_summary_counts_success_and_failure_without_wallet_spam(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
            event=self.event();event.update(type='mint_summary',chain='bsc',projectName='GEODE',totalWallets=10,successWallets=8,failedWallets=2,mintedQuantity=8,tokenIds=['1'],transactionHashes=[],reasons=['simulation_failed'],revertedWallets=1,notExecutedWallets=1)
            self.assertTrue(mintgo_alerts.accept(event)['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate']);self.assertEqual(send.call_count,1)
            text=send.call_args.args[1];self.assertIn('成功 8 个，失败或未执行 2 个',text);self.assertIn('合计成功 Mint：8',text)
            bad={**event,'successWallets':9}
            with self.assertRaises(ValueError):mintgo_alerts.accept(bad)
    def test_sale_project_summary_is_single_and_reports_received_wbnb(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
            event=self.event();event.update(type='sale_summary',chain='bsc',projectName='GEODE',soldQuantity=5,failedTransactions=1,remainingQuantity=0,tokenIds=['1','2'],transactionHashes=[],paymentSymbol='WBNB',netPaymentWei='1230000000000000')
            self.assertTrue(mintgo_alerts.accept(event)['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate']);self.assertEqual(send.call_count,1)
            text=send.call_args.args[1];self.assertIn('已卖出：5 个',text);self.assertIn('失败：1 笔',text);self.assertIn('0.00123 WBNB',text)
    def test_native_floor_sale_reports_actual_currency_and_still_deduplicates(self):
        for chain,symbol in [('bsc','BNB'),('ethereum','ETH'),('robinhood','HYPE')]:
            with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
                event=self.event();event.update(type='sale_summary',chain=chain,projectName='Fixture',soldQuantity=1,failedTransactions=0,remainingQuantity=0,tokenIds=['1'],transactionHashes=[],paymentSymbol=symbol,netPaymentWei='1230000000000000')
                self.assertTrue(mintgo_alerts.accept(event)['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate']);self.assertEqual(send.call_count,1)
                self.assertIn('0.00123 '+symbol,send.call_args.args[1])
    def test_usdg_six_decimal_and_mixed_currency_summary(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send') as send:
            event=self.event();event.update(type='sale_summary',soldQuantity=2,failedTransactions=0,remainingQuantity=0,tokenIds=['1','2'],transactionHashes=[],paymentSymbol='USDG',paymentDecimals=6,netPaymentWei='1230000',payments=[{'symbol':'USDG','decimals':6,'amount':'1230000'},{'symbol':'ETH','decimals':18,'amount':'1000000000000000'}])
            self.assertTrue(mintgo_alerts.accept(event)['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate']);self.assertEqual(send.call_count,1)
            text=send.call_args.args[1];self.assertIn('1.23 USDG + 0.001 ETH',text)
    def event(self):return {'type':'mint_confirmed','chain':'robinhood','contract':'0x'+'1'*40,'wallet':'0x'+'2'*40,'transactionHash':'0x'+'3'*64,'tokenId':'1','observedAt':time.time()}
    def test_mint_dedup_and_ambiguous_delivery_not_retried(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send',side_effect=RuntimeError('network')) as send:
            first=mintgo_alerts.accept(self.event());second=mintgo_alerts.accept(self.event())
            self.assertEqual(first['state'],'delivery_unknown_no_automatic_retry');self.assertTrue(second['duplicate']);self.assertEqual(send.call_count,1)
    def test_unreviewed_holder_and_stale_events_rejected(self):
        event=self.event();event['observedAt']-=600
        with self.assertRaises(ValueError):mintgo_alerts.accept(event)
        event=self.event();event.update(type='holder_eligible',reviewed=False)
        with self.assertRaises(ValueError):mintgo_alerts.accept(event)

    def test_detailed_wallet_outcomes_and_timeout_alarm(self):
        event=self.event()
        event.update(type='follow_mint_blocked',reason='wallet_pending_timeout',totalWallets=2,successWallets=0,failedWallets=0,pendingWallets=2,
            walletResults=[{'wallet':'0x'+'2'*40,'status':'pending','reason':'wallet_pending_timeout'},
                           {'wallet':'0x'+'4'*40,'status':'pending','reason':'wallet_pending_timeout'}])
        preview=mintgo_alerts.accept(event,dry_run=True)
        self.assertIn('阻塞超过5分钟',preview['content'])
        self.assertIn('待确认 2 个',preview['content'])
        self.assertIn('钱包 0x222222',preview['content'])
        event['walletResults'][1]['wallet']=event['walletResults'][0]['wallet']
        with self.assertRaises(ValueError):mintgo_alerts.accept(event,dry_run=True)
    def test_mixed_wallet_result_requires_matching_counts_and_confirmed_hash(self):
        event=self.event()
        event.update(type='follow_mint_blocked',reason='wallet_pending_or_requires_review',totalWallets=2,successWallets=1,failedWallets=0,pendingWallets=1,
            walletResults=[{'wallet':'0x'+'2'*40,'status':'confirmed','quantity':1,'transactionHash':'0x'+'3'*64},
                           {'wallet':'0x'+'4'*40,'status':'pending','reason':'wallet_pending_or_requires_review'}])
        preview=mintgo_alerts.accept(event,dry_run=True)
        self.assertIn('成功 1 个，待确认 1 个',preview['content'])
        del event['walletResults'][0]['transactionHash']
        with self.assertRaises(ValueError):mintgo_alerts.accept(event,dry_run=True)
