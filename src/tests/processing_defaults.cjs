const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync('lab/features/processing/web/processing.js','utf8');
const options=source.slice(source.indexOf("function processingProfile()"),source.indexOf("function processingRecording()"));
const context={};
vm.createContext(context);
vm.runInContext(options,context);
assert.deepEqual(JSON.parse(JSON.stringify(context.processingProfile())),{id:"ru-single-voice-react",version:"5"});
assert.deepEqual(JSON.parse(JSON.stringify(context.processingTools())),{
  react_v5:{assemble:true,reconcile:true,reason_mode:"local"}
});
assert.doesNotMatch(fs.readFileSync("lab/web/index.html","utf8"),/id="(?:run-profile|experiment-profile|v4-controls|experiment-v4-controls)"/);
console.log("LOCAL_PIPELINE_OK");
