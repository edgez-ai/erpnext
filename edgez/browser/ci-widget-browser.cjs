/* Disposable MCP host fixture: actual bundled SDK and Chromium, synthetic data. */
const {chromium}=require('playwright');
const http=require('node:http');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const widget=fs.readFileSync('../control/edgez_control/finance-widget.html','utf8');
const privateText='SYNTHETIC-WIDGET-PRIVATE-DETAIL';
const server=http.createServer((req,res)=>{
  if(req.url==='/widget'){
    res.writeHead(200,{'Content-Type':'text/html','Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'"});
    res.end(widget);return;
  }
  res.writeHead(200,{'Content-Type':'text/html'});
  res.end(`<!doctype html><script>
  window.calls=[];window.forwarded=[];window.opened=[];window.revoked=false;
  addEventListener('message',event=>{
    if(event.source!==document.querySelector('iframe').contentWindow)return;
    const m=event.data;
    const reply=result=>event.source.postMessage({jsonrpc:'2.0',id:m.id,result},'*');
    if(m.method==='ui/initialize')reply({protocolVersion:'2026-01-26',hostInfo:{name:'Synthetic host',version:'1'},hostCapabilities:{serverTools:{},openLinks:{}},hostContext:{theme:'light',displayMode:'inline',...(location.search?{'openai/deepLink':{url:'/bank-transactions/ACC-BTN-2'}}:{})}});
    else if(m.method==='ui/notifications/initialized')event.source.postMessage({jsonrpc:'2.0',method:'ui/notifications/tool-result',params:{content:[],structuredContent:{transaction_ids:['ACC-BTN-1','ACC-BTN-2']}}},'*');
    else if(m.method==='tools/call'){
      window.calls.push(m.params);
      if(window.revoked){reply({isError:true,content:[{type:'text',text:'Connect required'}]});return;}
      if(m.params.name==='widget-invoice-matches'){reply({content:[],_meta:{'edgez/matching':{notice:'Synthetic exact matches only',candidates:[{doctype:'Sales Invoice',name:'CI-INV-1',currency:'SEK',outstanding_amount:42,party_name:'Synthetic customer',action:'draft_payment',exact_amount:true,difference:'0.00',evidence:['Exact remaining amount'],erp_url:'https://erp.example.invalid/desk/sales-invoice/CI-INV-1'}]}}});return;}
      if(m.params.name==='widget-prepare-bank-match'){reply({content:[],_meta:{'edgez/matching':{preview_id:'a'.repeat(48),transaction:'ACC-BTN-1',doctype:'Sales Invoice',document_name:'CI-INV-1',amount:'42.00',currency:'SEK',action:'draft_payment',effect:'Create an unsubmitted draft only'}}});return;}
      if(m.params.name==='widget-apply-bank-match'){reply({content:[],_meta:{'edgez/matching':{draft:true,name:'CI-PE-1',erp_url:'https://erp.example.invalid/desk/payment-entry/CI-PE-1'}}});return;}
      reply({content:[],_meta:{'edgez/transaction':{name:m.params.arguments.name,date:'2026-01-02',description:'${privateText}',bank_party_iban:'SYNTHETIC-PRIVATE-ACCOUNT',erp_url:'https://erp.example.invalid/desk/bank-transaction/'+m.params.arguments.name}}});
    }else if(m.method==='ui/open-link'){window.opened.push(m.params);reply({});
    }else if(['ui/message','ui/update-model-context','sampling/createMessage'].includes(m.method)){window.forwarded.push(m);reply({});}
  });</script><iframe title="Finance transaction viewer" src="/widget" style="width:900px;height:700px"></iframe>`);
});
(async()=>{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const browser=await chromium.launch({headless:true});
  try{
    const page=await browser.newPage();const logs=[];const failures=[];
    page.on('console',msg=>logs.push(msg.text()));page.on('pageerror',error=>failures.push(error.message));
    await page.route('**/*',route=>new URL(route.request().url()).hostname==='127.0.0.1'?route.continue():route.abort());
    const origin='http://127.0.0.1:'+server.address().port;
    await page.goto(origin);
    const frame=page.frameLocator('iframe');
    await frame.getByRole('button',{name:'ACC-BTN-1',exact:true}).click();
    await frame.getByText(privateText,{exact:true}).waitFor();
    assert.deepEqual(await page.evaluate(()=>window.calls.map(({name,arguments:args})=>({name,arguments:args}))),[{name:'widget-bank-transaction',arguments:{name:'ACC-BTN-1'}}]);
    assert.deepEqual(await page.evaluate(()=>window.forwarded),[]);
    const erpLink=frame.getByRole('link',{name:'Open in ERPNext',exact:true});
    assert.equal(await erpLink.getAttribute('href'),'https://erp.example.invalid/desk/bank-transaction/ACC-BTN-1');
    await erpLink.click();
    await page.waitForFunction(()=>window.opened.length===1);
    assert.deepEqual(await page.evaluate(()=>window.opened),[{url:'https://erp.example.invalid/desk/bank-transaction/ACC-BTN-1'}]);
    await frame.getByRole('button',{name:'Find invoice matches',exact:true}).click();
    await frame.getByRole('button',{name:'Review payment draft',exact:true}).click();
    await frame.getByRole('checkbox').check();
    await frame.getByRole('button',{name:'Create payment draft',exact:true}).click();
    await frame.getByRole('heading',{name:'Payment draft saved',exact:true}).waitFor();
    assert.deepEqual(await page.evaluate(()=>window.forwarded),[]);
    assert.equal((await page.evaluate(()=>window.calls)).filter(call=>call.name==='widget-apply-bank-match').length,1);
    await page.evaluate(()=>window.revoked=true);
    await frame.getByRole('button',{name:'Refresh details',exact:true}).click();
    await frame.getByText(/Details unavailable/).waitFor();
    assert.equal(await frame.getByText(privateText,{exact:true}).count(),0);
    await page.goto(origin+'/?deep-link');
    await frame.getByRole('heading',{name:'ACC-BTN-2',exact:true}).waitFor();
    assert.equal((await page.evaluate(()=>window.calls))[0].arguments.name,'ACC-BTN-2');
    assert.deepEqual(await page.evaluate(()=>window.forwarded),[]);
    assert.equal(logs.some(text=>text.includes(privateText)||text.includes('SYNTHETIC-PRIVATE-ACCOUNT')),false);
    assert.deepEqual(failures,[]);
    console.log('Chromium MCP widget passed: SDK handshake, clickable IDs, UI-only details, deep links, revocation and no model-context messages or payload logs');
  }finally{await browser.close();await new Promise(resolve=>server.close(resolve));}
})().catch(error=>{console.error(error.name+': '+error.message);process.exitCode=1;});
