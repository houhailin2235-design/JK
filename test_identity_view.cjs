const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('index.html','utf8');
const label=vm.runInNewContext('('+html.match(/function identityLabel\(rows,meta=\{\}\)\{[\s\S]*?\n\}/)[0]+')');
assert.match(label([]),/待核实/);
assert.match(label([{venue:'Gate',identity:'verified'},{venue:'OKX',identity:'verified'}]),/全部已确认（本次比较 2\/2 平台）/);
assert.match(label([{venue:'Gate',identity:'verified'},{venue:'OKX',identity:'candidate'}]),/部分已确认/);
assert.match(label([{venue:'Gate',identity_verified:true},{venue:'Gate',identity_verified:false}]),/身份待核实/);
assert.doesNotMatch(label([{venue:'Gate',identity_verified:'true'}]),/全部已确认/);
assert.match(label([{venue:'Gate'},{venue:'Bitget'}],{name_match:true,contract_conflict:false}),/名称匹配候选（CA待核实）/);
const notify=vm.runInNewContext('('+html.match(/function anomalyNotifyEligible\(a,now=[\s\S]*?\n\}/)[0]+')');
const event={type:'cex_cross_spread',price:1,observed_at:100,cex_spread_percent:60,buy_venue:'Gate',sell_venue:'Bitget',cex_depth_review:{
  asset_identity:{rows:[{venue:'Gate',identity_verified:true},{venue:'Bitget',identity_verified:true}]},
  book_valid_until:115,current_reference_spread_percent:60,amounts:[{full_depth:true,book_net_before_transfer_usdt:'4'}]}};
assert.equal(notify(event,100),true);
assert.equal(notify({...event,cex_depth_review:{...event.cex_depth_review,funding_review:{status:'blocked'}}},100),false);
const closed={...event,cex_depth_review:{...event.cex_depth_review,asset_identity:{rows:[{venue:'Gate',identity_verified:true,funding_networks:[{withdraw:false}]},{venue:'Bitget',identity_verified:true}]}}};
assert.equal(notify(closed,100),false);
closed.cex_depth_review.asset_identity.rows[0].funding_networks[0].withdraw=null;
assert.equal(notify(closed,100),true);
assert.equal(notify({...event,cex_depth_review:{...event.cex_depth_review,asset_identity:{...event.cex_depth_review.asset_identity,name_conflict:true}}},100),false);
assert.match(label(event.cex_depth_review.asset_identity.rows,{known_project_conflict:true}),/已知项目不同，已拦截/);
assert.equal(notify({...event,cex_spread_percent:19.99},100),false);
assert.equal(notify({...event,cex_spread_percent:20,cex_depth_review:{...event.cex_depth_review,current_reference_spread_percent:20}},100),true);
assert.equal(notify(event,116),false);
assert.equal(notify({...event,cex_depth_review:{...event.cex_depth_review,asset_identity:{rows:[]}}},100),false);
assert.equal(notify({...event,cex_depth_review:{...event.cex_depth_review,current_reference_spread_percent:19}},100),false);
const candidate={...event,cex_depth_review:{...event.cex_depth_review,asset_identity:{name_match:true,contract_conflict:false,rows:[{venue:'Gate'},{venue:'Bitget'}]}}};
assert.equal(notify(candidate,100),true);
candidate.cex_depth_review.asset_identity.contract_conflict=true;
assert.equal(notify(candidate,100),false);
const missing={...event,cex_depth_review:{...event.cex_depth_review,asset_identity:{details_missing:true,name_conflict:false,contract_conflict:false,rows:[{venue:'Gate'},{venue:'Bitget'}]}}};
assert.equal(notify(missing,100),true);
assert.match(label(missing.cex_depth_review.asset_identity.rows,missing.cex_depth_review.asset_identity),/身份待核实候选（资料缺失）/);
missing.cex_depth_review.asset_identity.name_conflict=true;
assert.equal(notify(missing,100),false);
assert.equal(notify({type:'cex_surge',price:1,observed_at:100,rise_percent:25},100),true);
for(const script of html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g))new vm.Script(script[1]);
console.log('identity summary, partial confirmation and inline JS checks passed');


const alphaEvent={...event,buy_venue:'Binance Alpha',cex_depth_review:{...event.cex_depth_review,asset_identity:{rows:[{venue:'Binance Alpha',identity_verified:true},{venue:'Bitget',identity_verified:true}]}}};
assert.equal(notify(alphaEvent,100),true);
alphaEvent.cex_depth_review.asset_identity.rows[0].identity_verified=false;
assert.equal(notify(alphaEvent,100),false);
