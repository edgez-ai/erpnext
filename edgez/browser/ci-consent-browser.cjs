// Exercise the real consent CSP in isolated Chromium, without real OAuth grants.
const { chromium } = require('playwright');
const http = require('node:http');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { policy, callback } = JSON.parse(fs.readFileSync('/tmp/edgez-browser-policy/policy.json','utf8'));
assert.equal(callback,'https://chatgpt.com/connector_platform_oauth_redirect');
const server = http.createServer((req,res)=>{
  if(req.method==='POST') {res.writeHead(302,{Location:req.url==='/other'?'https://unapproved.invalid/callback':callback+'?code=synthetic&state=synthetic'});res.end();return;}
  const csp=req.url==='/control'?policy.replace(' '+callback,''):policy;
  res.writeHead(200,{'Content-Type':'text/html','Content-Security-Policy':csp});
  res.end('<title>Synthetic consent</title><form method="post" action="'+(req.url==='/other'?'/other':'/approve')+'"><button>Test synthetic return</button></form>');
});
(async()=>{
 let browser;
 try {
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base='http://127.0.0.1:'+server.address().port;
  browser=await chromium.launch({headless:true});
  for(const path of ['/control','/allowed','/other']) {
   const context=await browser.newContext();
   let reached=0;
   await context.route('https://chatgpt.com/connector_platform_oauth_redirect?**',async route=>{reached++;await route.fulfill({contentType:'text/html',body:'<title>Synthetic callback reached</title>'});});
   await context.route('https://unapproved.invalid/**',route=>route.abort());
   const page=await context.newPage();
   await page.addInitScript(()=>{
    window.formBlocked=false;
    document.addEventListener('securitypolicyviolation',event=>{if(event.effectiveDirective==='form-action')window.formBlocked=true;});
   });
   await page.goto(base+path);
   try {await page.getByRole('button',{name:'Test synthetic return',exact:true}).click();}
   catch(error) {if(path==='/allowed')throw error;}
   if(path==='/allowed') {
    await page.waitForURL(callback+'?**',{timeout:10000});
    assert.equal(await page.title(),'Synthetic callback reached');assert.equal(reached,1);
   } else {
    await page.waitForFunction(()=>window.formBlocked===true,null,{timeout:10000});
    assert.equal(page.url(),base+path);assert.equal(reached,0);
   }
   await context.close();
  }
  console.log('Chromium consent CSP passed: deployed callback allowed; old self-only policy and unapproved origins blocked; no real OAuth consent or external requests');
 } finally {if(browser)await browser.close();server.close();}
})().catch(error=>{console.error(error.name+': '+error.message);process.exitCode=1;});
