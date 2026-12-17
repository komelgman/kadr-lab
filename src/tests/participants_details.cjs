const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
 constructor(){this.children=[];this.textContent='';this.classList={add(){}};}
 append(...items){this.children.push(...items);}
 replaceChildren(){this.children=[];}
 get text(){return this.textContent+this.children.map(item=>item.text||'').join(' ');}
}
const context={window:{},document:{createElement(){return new Element();}}};
vm.runInNewContext(fs.readFileSync('lab/features/participants/web/details.js','utf8'),context);
const node=new Element(),base={utterance_id:'u1',participant_decision:{status:'available',fields:{},question:'Legacy question'}};
context.window.KadrParticipants.render(node,base);assert.match(node.text,/Legacy question/);
context.window.KadrParticipants.render(node,{...base,clarification_questions:[{kind:'audio',question:'Missing words?'}],reasoning:{status:'finished',actions:3,reason_calls:1,
 choices:[{utterance_id:'u1',tools:['context','audio'],status:'accepted'}],steps:[{utterance_id:'u1',action:'audio',status:'available',parallel:true,input_changed:true},
 {utterance_id:'u1',action:'translate',status:'available',automatic:true},{utterance_id:'u2',action:'PRIVATE_OTHER',status:'failed'}]}});
assert.match(node.text,/Reason.*Уточнить контекст.*Повторить ASR/s);
assert.match(node.text,/параллельно.*вход изменился/s);assert.match(node.text,/автоматически/);
assert.match(node.text,/Missing words/);assert.doesNotMatch(node.text,/Legacy question|PRIVATE_OTHER/);
console.log('PARTICIPANTS_DETAILS_OK legacy, choices, parallel, automatic EO, target filtering');
