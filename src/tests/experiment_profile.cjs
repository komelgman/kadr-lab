const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const controls={},events={};
const $=id=>controls[id]??={addEventListener(){}};
const window={addEventListener:(name,fn)=>events[name]=fn};
const current={id:'ru-single-voice-react',version:'5'};
vm.runInNewContext(fs.readFileSync('lab/features/experiments/web/runtime.js','utf8'),
  {window,$,setInterval(){},processingProfile:()=>current});
function select(profile,react_v5={}){
  events['kadr:experiment']({detail:{conditions:{profile,react_v5},execution:null}});
  return $('experiment-start').disabled;
}
for(const profile of [null,{...current,version:'4'},{id:'retired',version:'5'}]){
  assert.equal(select(profile),true);
  assert.match($('experiment-access').textContent,/профил/i);
}
assert.equal(select(current),false);
assert.equal(select(current,{reason_mode:'decisions'}),true);
assert.doesNotMatch(fs.readFileSync('lab/web/index.html','utf8'),/evaluation-comparison-mode/);
console.log('EXPERIMENT_PROFILE_OK');
