// Offline interaction test for the Run now view. No network or browser required.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const {join}=require('node:path');
class Element{
 constructor(tag){this.tag=tag;this.children=[];this.events={};this.classList={toggle(){}}}
 before(){}
 append(...xs){this.children.push(...xs)}
 replaceChildren(...xs){this.children=xs}
 setAttribute(k,v){this[k]=v}
 addEventListener(k,f){this.events[k]=f}
 all(){return [this,...this.children.flatMap(c=>c.all())]}
 get elements(){return this.all().filter(c=>['input','button','select'].includes(c.tag))}
 querySelectorAll(){return this.elements}
 text(){return this.all().map(c=>c.textContent||'').join(' ')}
}
const document={querySelector:()=>new Element('root'),createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('text'),{textContent:t})};
const src=fs.readFileSync(join(__dirname,'../web/app.js'),'utf8');
const context={document,Node:Element,window:new Element('window'),FormData:class{constructor(){return [['receipt_id','receipt']]}}};
vm.runInNewContext(src.slice(0,src.lastIndexOf("show(authFromURL(),"))+
 "\nidentity={role:'customer'};this.open=async request=>{api=request;return render('Run now')}",context);
async function test(){
 const report={cycle:'2026-12',gross:120000,net:115000,status:'pending',allocations:[
  {kind:'wallet',status:'successful',requested:50000,destination_id:'a'},
  {kind:'beneficiary',status:'reserved',requested:30000,destination_id:'b'},
  {kind:'wallet',status:'skipped_insufficient',requested:90000,destination_id:'c'}]};
 let attempts=0,rev=0;
 const view=await context.open(async(path,method,body)=>{
  if(path.endsWith('/receipts'))return [{id:'receipt',cycle:report.cycle,gross_minor:report.gross}];
  if(path.endsWith('/preview'))return {revision:String(++rev),rows:[],gross_minor:report.gross,available_minor:report.net,remaining_minor:65000};
  if(path.endsWith('/runs')&&method==='POST'){
   attempts++;assert.equal(body.revision,String(rev));
   if(attempts===1)throw Error('unavailable');
   return report;
  }
  if(path.includes('/runs?'))return [{cycle:report.cycle,id:'run1'}];
  if(path.endsWith('/runs/run1'))return report;
  return [];
 });
 const find=text=>view.all().filter(n=>n.textContent===text);
 const click=text=>{assert.equal(find(text).length,1,text);return find(text)[0].events.click()};
 const form=view.all().filter(n=>n.tag==='form').at(-1);
 const preview=()=>form.events.submit({preventDefault(){}});
 const confirm='Confirm this allocation';
 await preview();await preview();
 assert.equal(find(confirm).length,1);
 const stale=find(confirm)[0];form.events.input();await stale.events.click();
 assert.equal(attempts,0);
 await preview();await click('Cancel preview');assert.equal(find(confirm).length,0);
 await preview();await click(confirm);assert.match(view.text(),/Check split history/);
 await click('View split 2026-12');assert.match(view.text(),/Pending · reserved/);
 await preview();await click(confirm);assert.equal(attempts,2);
 assert.match(view.text(),/Skipped · insufficient funds/);
 assert.match(view.text(),/Allocated to wallets: [^0-9]*500\.00 · Transferred to beneficiaries: [^0-9]*0\.00/);
 assert.equal(find(confirm).length,0);assert.equal(find('View transactions').length,1);
 console.log('Run now interaction checks passed');
}
test().catch(e=>{console.error(e);process.exitCode=1});
