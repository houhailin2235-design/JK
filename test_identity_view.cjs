const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync('index.html','utf8');
const label=vm.runInNewContext('('+html.match(/function identityLabel\(rows\)\{[\s\S]*?\n\}/)[0]+')');
assert.match(label([]),/待核实/);
assert.match(label([{venue:'Gate',identity:'verified'},{venue:'OKX',identity:'verified'}]),/全部已确认（本次比较 2\/2 平台）/);
assert.match(label([{venue:'Gate',identity:'verified'},{venue:'OKX',identity:'candidate'}]),/部分已确认/);
assert.match(label([{venue:'Gate',identity_verified:true},{venue:'Gate',identity_verified:false}]),/身份待核实/);
assert.doesNotMatch(label([{venue:'Gate',identity_verified:'true'}]),/全部已确认/);
for(const script of html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g))new vm.Script(script[1]);
console.log('identity summary, partial confirmation and inline JS checks passed');

