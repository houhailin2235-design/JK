import unittest,tempfile,time
from pathlib import Path
from unittest.mock import patch
import mintgo_alerts
class MintGoAlertsTest(unittest.TestCase):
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
    def test_follow_blocked_retry_until_provider_accepts(self):
        with tempfile.TemporaryDirectory(dir='D:/新建文件夹/新建文件夹/.codex-storage/temp') as d,patch.object(mintgo_alerts,'STATE',Path(d)/'state.json'),patch.object(mintgo_alerts.wechat_push,'settings',return_value={'enabled':True}),patch.object(mintgo_alerts.wechat_push,'send',side_effect=[RuntimeError('network'),None]) as send:
            event=self.event();event.update(type='follow_mint_blocked',reason='over_gas_budget');event.pop('transactionHash');event.pop('tokenId')
            self.assertFalse(mintgo_alerts.accept(event)['accepted'])
            state=__import__('json').loads(mintgo_alerts.STATE.read_text());next(iter(state.values()))['at']-=61;mintgo_alerts.STATE.write_text(__import__('json').dumps(state))
            self.assertTrue(mintgo_alerts.accept(event)['accepted']);self.assertTrue(mintgo_alerts.accept(event)['duplicate']);self.assertEqual(send.call_count,2)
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
