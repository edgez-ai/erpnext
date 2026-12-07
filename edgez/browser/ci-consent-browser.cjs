// Exercise consent CSP redirect enforcement without any external requests.
const { chromium } = require('playwright');
const http = require('node:http');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { policy, callback } = JSON.parse(fs.readFileSync('/tmp/edgez-browser-policy/policy.json','utf8'));
assert.equal(callback,'https://chatgpt.com/connector_platform_oauth_redirect');
assert.ok(policy.includes("form-action 'self' "+callback+';'));
const listen=server=>new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const close=server=>new Promise(resolve=>server.close(resolve));
let reached=0;
const destination=http.createServer((req,res)=>{
 reached++;res.writeHead(200,{'Content-Type':'text/html'});
 res.end('<title>Synthetic callback reached</title>');
});
let target;
const server=http.createServer((req,res)=>{
 if(req.method==='POST') {res.writeHead(302,{Location:req.url==='/other'?'http://127.0.0.1:1/unapproved':target+'?code=synthetic&state=synthetic'});res.end();return;}
 // Only the registered destination is mapped to a second local origin. This
 // preserves redirect/source-list enforcement without contacting ChatGPT.
 const csp=req.url==='/control'?policy.replace(' '+callback,''):policy.replace(callback,target);
 res.writeHead(200,{'Content-Type':'text/html','Content-Security-Policy':csp});
 res.end('<title>Synthetic consent</title><form method="post" action="'+(req.url==='/other'?'/other':'/approve')+'"><button>Test synthetic return</button></form>');
});
(async()=>{
 let browser;
 try {
  await listen(destination);await listen(server);
  target='http://127.0.0.1:'+destination.address().port+'/connector_platform_oauth_redirect';
  const base='http://127.0.0.1:'+server.address().port;
  browser=await chromium.launch({headless:true});
  for(const path of ['/control','/allowed','/other']) {
   const context=await browser.newContext();
   await context.route('**/*',route=>{
    const url=new URL(route.request().url());
    if(url.hostname!=='127.0.0.1')return route.abort();
    return route.continue();
   });
   const before=reached;
   const page=await context.newPage();
   await page.addInitScript(()=>{
    window.formBlocked=false;
    document.addEventListener('securitypolicyviolation',event=>{if(event.effectiveDirective==='form-action')window.formBlocked=true;});
   });
   await page.goto(base+path);
   try {await page.getByRole('button',{name:'Test synthetic return',exact:true}).click();}
   catch(error) {if(path==='/allowed')throw error;}
   if(path==='/allowed') {
    await page.waitForURL(target+'?**',{timeout:10000});
    await page.waitForLoadState('domcontentloaded');
    assert.equal(await page.title(),'Synthetic callback reached');assert.equal(reached,before+1);
   } else {
    await page.waitForFunction(()=>window.formBlocked===true,null,{timeout:10000});
    assert.equal(page.url(),base+path);assert.equal(reached,before);
   }
   await context.close();
  }
  console.log('Chromium consent CSP passed: mapped registered callback allowed; old self-only policy and unapproved origins blocked; local fixture only');
 } finally {if(browser)await browser.close();await close(server);await close(destination);}
})().catch(error=>{console.error(error.name+': '+error.message);process.exitCode=1;});
