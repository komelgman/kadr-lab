const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('lab/features/processing/web/processing.js','utf8');
const fn=source.split('\n').find(line=>line.startsWith('function processingProfile()'));
// A selection left by an old client cannot bring a retired profile back.
for (const selected of ['ru-single-voice','ru-single-voice-react','ru-single-voice-react/3','ru-single-voice-react/4']) {
  const context={$:()=>({value:selected})};
  vm.createContext(context);
  vm.runInContext(fn,context);
  assert.equal(context.processingProfile().version,'5');
  assert.equal(context.processingProfile().id,'ru-single-voice-react');
}
const html=fs.readFileSync('lab/web/index.html','utf8');
assert.doesNotMatch(html,/value="ru-single-voice(?:-react)?(?:\/[1-4])?"/);
console.log('SINGLE_RELEASE_PROFILE_OK');
