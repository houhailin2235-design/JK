const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('index.html','utf8');
for(const match of html.matchAll(/<script>([\s\S]*?)<\/script>/g))new vm.Script(match[1]);
const category=vm.runInNewContext('('+html.match(/function arbCategory\(p\)\{[^\n]+/)[0]+')');
assert.equal(category({stale:false,positive_quote:true,route_quality_passed:true}),'candidate');
assert.equal(category({stale:true,positive_quote:true,route_quality_passed:true}),'stale');
assert.equal(category({stale:false,positive_quote:false,route_quality_passed:false}),'rejected');
assert.equal(category({stale:false,positive_quote:true}),'rejected','legacy unchecked positives must fail closed');
console.log('arb UI script syntax and candidate/failed/stale separation passed');
const cexNotify=vm.runInNewContext('('+html.match(/function cexNotifyEligible\(a,now=[^\n]+/)[0]+')',{stablecoinSymbols:new Set('USDT USD1 USDC FDUSD DAI USDS USDD TUSD USDP PYUSD USDE FRAX GUSD RLUSD'.split(' '))});
const crash={type:'cex_crash',price:0.023,observed_at:1000,drop_percent:25};
assert.equal(cexNotify(crash,1000),true);
assert.equal(cexNotify({...crash,push_liquidity_verified:false},1000),true);
for(const change of [{drop_percent:24.99},{stale:true},{observed_at:900},{price:0},{drop_percent:Infinity},{type:'extreme_spread'}])
  assert.equal(cexNotify({...crash,...change},1000),false);
console.log('independent CEX browser notification thresholds and freshness passed');

