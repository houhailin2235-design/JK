"""Password-protected, read-only cloud dashboard. Secrets are runtime variables."""
import base64
import hmac
import json
import os
import threading
from http.server import ThreadingHTTPServer
import monitor
import blockbeats
import equation_news
import flap_apps
import gate_review
import wechat_push
import dex_quotes
import cex_review
import mintgo_alerts
import cex_anomalies
import futures_market
import asset_filter
import alpha_market
from cex_market import run as cex_run


def handler_for(password):
    expected='Basic '+base64.b64encode(('admin:'+password).encode()).decode()
    class CloudHandler(monitor.Handler):
        def authenticated(self):
            if hmac.compare_digest(self.headers.get('Authorization','').encode(),expected.encode()):return True
            self.send_response(401)
            self.send_header('WWW-Authenticate','Basic realm="Private token radar", charset="UTF-8"')
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            return False

        def do_GET(self):
            if self.path=='/mintgo/healthz':
                self.push_response({'service':'xlin','mintgoNotifications':'v3_explicit_execution','notificationFormatVersion':3,'deployment':os.environ.get('NF_DEPLOYMENT_SHA'),'followWalletNotifications':True,'readOnlyWallets':True});return
            if self.path=='/healthz':
                apps=flap_apps.status()
                eqn=equation_news.status()
                self.push_response({'ok':True,'alert_thresholds':{'ordinary_crash_percent':50,'ordinary_spread_percent':50,'stable_spot_crash_percent':5,'stable_cross_spread_percent':20,'stable_dex_spread_percent':25,'surge_percent':25},'gate_leveraged_filtered':len(asset_filter.GATE_LEVERAGED),'binance_alpha':alpha_market.status(),'binance_futures':futures_market.status(),'features':['flap_apps_v1','gate_review_v1','asset_batch_v1','push_liquidity_v2','equation_alpha_v1','equation_alpha_only_v1','cex_crash_independent_v1','multi_cex_review_v1','bitget_anomalies_v1','kucoin_removed_v1','asset_identity_labels_v1','cross_push_verified_v1','project_name_candidates_v1','cross_spread_50_v1','missing_identity_candidates_v1','cex_funding_status_v1','strict_project_conflicts_v1','closed_funding_block_v1','binance_futures_v1','cross_spread_20_v1','alpha_cross_spread_v1','gate_leveraged_excluded_v1','alerts_50_stables_unchanged_v1'],'flap_apps_ready':apps['updated'] is not None and not apps['error'],'equation_alpha_ready':eqn['updated'] is not None and not eqn['error'],'bitget_stream_connected':cex_anomalies.status()['connected'],'bitget_stream_subscribed':cex_anomalies.status()['subscribed']});return
            if not self.authenticated():return
            if self.path=='/api/alpha/status':
                self.push_response(alpha_market.status());return
            if self.path=='/api/futures/status':
                self.push_response(futures_market.status());return
            if self.path=='/':
                page=(monitor.ROOT/'index.html').read_text(encoding='utf-8')
                page=page.replace('<h1>','<style>#news-key,#news-save,#news-enabled,#news-mode,#push-token,#push-save,#push-enabled{display:none!important}</style><p>云端看板；密钥与推送开关请在平台 Runtime variables 设置。登录用户名：admin。</p><h1>',1)
                page=page.replace('Token仅保存在本机D盘配置文件，不返回到页面。','Token通过云平台运行时密钥注入，不返回到页面。')
                page=page.replace('电脑需要保持运行。','监控由云端运行，无需本地电脑开机。')
                page=page.replace('电脑与监控进程需保持运行。','云端监控进程需保持运行，无需本地电脑开机。')
                claw_on=os.environ.get('CLAWBOT_SPREAD_ENABLED','false').lower()=='true'
                page=page.replace('<h1>',f'<p>ClawBot价差提醒：{"已开启" if claw_on else "未开启"}；服务号继续接收原有提醒。</p><h1>',1)
                page=page.replace('<button id="push-test">发送测试消息</button>','<button id="push-test">发送测试消息</button><button id="clawbot-test">测试 ClawBot 价差通道</button>')
                page=page.replace('</script>','''
el('clawbot-test').onclick=()=>pushAction('/api/push/test',{channel:'clawbot'});
</script>''',1)
                body=page.encode()
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Cache-Control','no-store')
                self.end_headers();self.wfile.write(body);return
            super().do_GET()

        def do_POST(self):
            if not self.authenticated():return
            if self.path in ('/api/mintgo/notify','/api/mintgo/preview'):
                try:
                    size=int(self.headers.get('Content-Length','0'))
                    if not 0<size<=16384 or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise ValueError('Invalid notification body')
                    result=mintgo_alerts.accept(json.loads(self.rfile.read(size)),dry_run=self.path.endswith('/preview'))
                    self.push_response(result,200 if result.get('accepted') or result.get('preview') else 503)
                except (ValueError,TypeError):self.push_response({'error':'invalid_notification'},400)
                except Exception:self.push_response({'error':'notification_unavailable'},503)
                return
            # Only the explicit test action is writable; configuration stays platform-only.
            expected_origin='https://'+self.headers.get('Host','')
            if (self.path not in ('/api/push/test','/api/arb/quote','/api/gate/review','/api/cex-review') or self.headers.get('Origin')!=expected_origin
                    or self.headers.get('Content-Type','').split(';')[0]!='application/json'):
                self.push_response({'error':'云端只读；测试请求必须来自当前看板'},403);return
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=4096:raise ValueError('请求长度无效')
                data=json.loads(self.rfile.read(length))
                if self.path=='/api/cex-review':
                    self.push_response(cex_review.manual_review(data));return
                if self.path=='/api/gate/review':
                    self.push_response(gate_review.review(data));return
                if self.path=='/api/arb/quote':
                    self.push_response(dex_quotes.manual_quote(data));return
                if not isinstance(data,dict) or set(data)-{'channel'}:raise ValueError('测试请求格式无效')
                channel=data.get('channel','wechat')
                if channel not in ('wechat','clawbot'):raise ValueError('推送渠道无效')
                title='ClawBot价差通道测试' if channel=='clawbot' else '云端雷达：微信推送测试'
                result=wechat_push.send(title,'此消息由 Northflank 云端发送。ClawBot仅接收达到阈值的价差提醒；服务号继续接收原有提醒。此条仅为通道测试。',test=True,channel=channel)
                self.push_response(result)
            except Exception as e:
                self.push_response({'error':str(e) if isinstance(e,ValueError) else '测试失败，请检查云端推送配置'},400)
    return CloudHandler


def main():
    password=os.environ.get('DASHBOARD_PASSWORD','')
    if len(password)<16:raise SystemExit('Set DASHBOARD_PASSWORD with at least 16 characters before deploying')
    config=json.loads((monitor.ROOT/'config.json').read_text(encoding='utf-8'))
    server=ThreadingHTTPServer(('0.0.0.0',int(os.environ.get('PORT','8080'))),handler_for(password))
    for target,args in [(futures_market.run,(monitor.publish,)),(dex_quotes.run,(monitor.quote_inputs,)),(cex_review.run,(monitor.quote_inputs,)),(wechat_push.worker,()),(blockbeats.run,(wechat_push.enqueue,)),(equation_news.run,(wechat_push.enqueue,)),(flap_apps.run,(wechat_push.enqueue,)),
                        (cex_run,(monitor.get,monitor.publish,monitor.Detector,config,monitor.STATE,monitor.LOCK)),
                        (monitor.worker,(config,))]:
        threading.Thread(target=target,args=args,daemon=True).start()
    print('Cloud radar started; dashboard requires authentication; health at /healthz',flush=True)
    server.serve_forever()


if __name__=='__main__':main()

