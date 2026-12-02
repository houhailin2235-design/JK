import unittest,tempfile,time
from pathlib import Path
from unittest.mock import patch
import mintgo_alerts
class MintGoAlertsTest(unittest.TestCase):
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
