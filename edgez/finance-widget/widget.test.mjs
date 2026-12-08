import {test} from 'node:test';
import assert from 'node:assert/strict';
import {startViewer} from './viewer.js';

class Node {
  constructor(){this.children=[];this.attributes={};this.events={};this.textContent='';}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(name,value){this.attributes[name]=value;}
  addEventListener(name,fn){this.events[name]=fn;}
}
function fixture(){
  const nodes=Object.fromEntries(['transactions','details','status'].map(name=>[name,new Node()]));
  const calls=[];let host={};let handler;
  const app={connect:async()=>{},getHostContext:()=>host,addEventListener:(_,fn)=>handler=fn,
    callServerTool:async args=>{calls.push(args);return {content:[],_meta:{'edgez/transaction':{name:args.arguments.name,description:'<img src=x onerror=alert(1)>',bank_party_iban:'synthetic-private'}}};}};
  const document={getElementById:name=>nodes[name],createElement:()=>new Node()};
  const viewer=startViewer(app,document);
  return {app,nodes,calls,viewer,setHost:value=>{host=value;handler();}};
}
test('click fetches UI-only detail and renders sensitive values as text',async()=>{
  const f=fixture();await f.app.connect();
  f.app.ontoolresult({structuredContent:{transaction_ids:['ACC-BTN-1']}});
  assert.equal(f.calls.length,0);
  await f.nodes.transactions.children[0].events.click();
  assert.deepEqual(f.calls,[{name:'widget-bank-transaction',arguments:{name:'ACC-BTN-1'}}]);
  assert.equal(f.nodes.details.hidden,false);
  assert.ok(f.nodes.details.children[1].children.some(node=>node.textContent==='synthetic-private'));
  assert.ok(f.nodes.details.children[1].children.some(node=>node.textContent==='<img src=x onerror=alert(1)>'));
});
test('revocation clears previously displayed details',async()=>{
  const f=fixture();await f.app.connect();await f.viewer.load('ACC-BTN-1');
  f.app.callServerTool=async()=>({isError:true,_meta:{'mcp/www_authenticate':['Bearer test']}});
  await f.viewer.load('ACC-BTN-1');assert.equal(f.nodes.details.hidden,true);
  assert.equal(f.nodes.details.children.length,0);assert.match(f.nodes.status.textContent,/unavailable/);
});
test('deep links use authenticated bridge, reject arbitrary document types',async()=>{
  const f=fixture();await f.app.connect();
  f.setHost({'openai/deepLink':{url:'/User/Administrator'}});assert.equal(f.calls.length,0);
  f.setHost({'openai/deepLink':{url:'/bank-transactions/ACC-BTN-2'}});
  assert.equal(f.calls[0].arguments.name,'ACC-BTN-2');
});
test('late response cannot replace a newer transaction',async()=>{
  const f=fixture();await f.app.connect();let finish;
  f.app.callServerTool=()=>new Promise(resolve=>finish=resolve);
  const first=f.viewer.load('ACC-BTN-1');
  f.app.callServerTool=async()=>({content:[],_meta:{'edgez/transaction':{name:'ACC-BTN-2'}}});
  await f.viewer.load('ACC-BTN-2');
  finish({_meta:{'edgez/transaction':{name:'ACC-BTN-1'}}});await first;
  assert.equal(f.nodes.details.children[0].textContent,'ACC-BTN-2');
});
test('viewer never forwards private values to model, storage or direct HTTP',async()=>{
  const {readFile}=await import('node:fs/promises');
  const source=await readFile(new URL('./viewer.js',import.meta.url),'utf8');
  for(const pattern of [/\.sendMessage\(/,/\.updateModelContext\(/,/\.fetch\(/,/\bfetch\(/,/localStorage\./,/console\./])assert.doesNotMatch(source,pattern);
});
test('ERP link opens through host without tokens, model messages or unsafe targets',async()=>{
  const f=fixture();await f.app.connect();const opened=[];
  f.app.getHostCapabilities=()=>({openLinks:{}});f.app.openLink=async value=>opened.push(value);
  const good='https://erp.example.invalid/desk/bank-transaction/ACC-BTN-1';
  for(const url of [good,good+'?token=secret','javascript:alert(1)',good.replace('https:','http:'),good.replace('ACC-BTN-1','ACC-BTN-2')]){
    f.app.callServerTool=async()=>({_meta:{'edgez/transaction':{name:'ACC-BTN-1',erp_url:url}}});
    await f.viewer.load('ACC-BTN-1');
    const link=f.nodes.details.children.find(node=>node.textContent==='Open in ERPNext');
    assert.equal(Boolean(link),url===good);
    if(link){assert.equal(link.target,'_blank');assert.equal(link.rel,'noopener noreferrer');await link.events.click({preventDefault(){}});}
  }
  assert.deepEqual(opened,[{url:good}]);
});
