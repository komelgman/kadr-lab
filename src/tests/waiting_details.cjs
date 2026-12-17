const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
class Element{
 constructor(){this.children=[];this.textContent='';this.classList={add(){}};}
 append(...items){this.children.push(...items);}
 replaceChildren(){this.children=[];}
 get text(){return this.textContent+this.children.map(item=>item.text||'').join(' ');}
}
const context={window:{},document:{createElement(){return new Element();}}};
vm.runInNewContext(fs.readFileSync('lab/features/waiting/web/details.js','utf8'),context);
vm.runInNewContext(fs.readFileSync('lab/features/participants/web/details.js','utf8'),context);
const node=new Element(),base={utterance_id:'u1',grammatical_gender:'unknown',addressee_grammatical_gender:'unknown',participant_decision:{status:'available',fields:{}}};
context.window.KadrParticipants.render(node,{...base,continuation:{status:'waiting',remaining_ms:2300,evidence_revision:0,question:'Who answered?'}});
assert.match(node.text,/Ожидает продолжение/);assert.match(node.text,/2[.,]3/);assert.match(node.text,/Who answered/);
context.window.KadrParticipants.render(node,{...base,continuation:{status:'final',outcome:'assumed',remaining_ms:0,evidence_revision:1,assumed_fields:['addressee_gender']}});
assert.match(node.text,/Род адресата предположен/);assert.match(node.text,/не подтверждён/);assert.match(node.text,/не определён/);
assert.doesNotMatch(node.text,/Who answered|undefined|NaN/);
context.window.KadrParticipants.render(node,{...base,continuation:{status:'final',outcome:'neutral',remaining_ms:0,evidence_revision:1}});
assert.match(node.text,/нейтральный/);assert.doesNotMatch(node.text,/предположен/);
context.window.KadrParticipants.render(node,{...base,continuation:{status:'cancelled',remaining_ms:0,evidence_revision:1}});
assert.match(node.text,/Ожидание отменено/);
context.window.KadrParticipants.render(node,{...base,continuation:{status:'final',outcome:'unavailable',reason_code:'source_failed',remaining_ms:0,evidence_revision:0}});
assert.match(node.text,/Не удалось прочитать продолжение/);
context.window.KadrParticipants.render(node,base);assert.doesNotMatch(node.text,/Ожидание|предположен/);
console.log('WAITING_DETAILS_OK waiting, final, assumption remains unknown, privacy, legacy');
