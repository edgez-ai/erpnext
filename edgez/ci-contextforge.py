"""Disposable integration: React BFF, ERP role gate and secret-free sessions."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
import httpx

client=httpx.Client(base_url='http://frontend:8080',trust_env=False,timeout=30,follow_redirects=False)
headers={'Host':'ci.example.invalid','X-Forwarded-Proto':'https','Origin':'https://ci.example.invalid','Accept':'text/html','Referer':'https://ci.example.invalid/contextforge/app/'}
for _ in range(90):
    try:
        if httpx.get('http://contextforge-ui:3000/healthz',timeout=5).status_code==200:break
    except httpx.HTTPError:pass
    time.sleep(2)
else:raise RuntimeError('Gateway UI did not become ready')
assert client.get('/contextforge/app/',headers=headers).status_code==403
assert client.get('/_edgez_contextforge_authorize',headers=headers).status_code==404
r=client.post('/api/method/login',headers=headers,data={'usr':'Administrator','pwd':Path('/run/erpnext-secrets/admin_password').read_text().strip()});assert r.status_code==200
sid=client.cookies.get('sid');assert sid and sid!='Guest'
def authenticated():
    values={'sid':sid}
    for key in ('bff_sid','bff_csrf'):
        value=client.cookies.get(key)
        if value:values[key]=value
    return {**headers,'Cookie':'; '.join(k+'='+v for k,v in values.items())}
r=client.get('/desk',headers=authenticated());assert r.status_code==200
csrf_erp=re.search(r"frappe.csrf_token\s*=\s*[\"']([^\"']+)",r.text).group(1)
password=json.loads(Path('/data/secrets.json').read_text())['PLATFORM_ADMIN_PASSWORD']
r=client.post('/api/method/frappe.client.set_value',headers={**authenticated(),'X-Frappe-CSRF-Token':csrf_erp},data={'doctype':'EdgeZ Control Settings','name':'EdgeZ Control Settings','fieldname':json.dumps({'gateway_admin_email':'admin@example.com','gateway_admin_password':password})});assert r.status_code==200
r=client.post('/api/method/edgez_control.api.launch_contextforge',headers={**authenticated(),'X-Frappe-CSRF-Token':csrf_erp});assert r.status_code==200,'Managed UI launch HTTP '+str(r.status_code)
assert r.json()['message']=={'url':'/contextforge/app/'} and password not in r.text and 'access_token' not in r.text
for key in ('bff_sid','bff_csrf'):
    cookie=next(c for c in client.cookies.jar if c.name==key)
    assert cookie.secure and cookie.path=='/contextforge/' and any(k.lower()=='httponly' for k in cookie._rest)
assert '.' not in client.cookies.get('bff_sid'),'Browser session must be opaque, not a gateway JWT'
r=client.get('/contextforge/auth/session',headers=authenticated());assert r.status_code==200
session=r.json();assert session['user']['is_admin'] and session['csrfToken'] and 'access_token' not in session
r=client.get('/contextforge/app/',headers=authenticated());assert r.status_code==200
assert "frame-ancestors 'self'" in r.headers.get('content-security-policy','')
assert r.headers.get('x-frame-options')=='SAMEORIGIN'
class Assets(HTMLParser):
    def __init__(self):super().__init__();self.urls=set()
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='script' and a.get('src'):self.urls.add(a['src'])
        if tag=='link' and a.get('rel')=='stylesheet' and a.get('href'):self.urls.add(a['href'])
assets=Assets();assets.feed(r.text)
local={u for u in assets.urls if u.startswith('/contextforge/assets/')};assert local
assert not any(u.startswith('/assets/') for u in assets.urls)
for path in local:
    response=client.get(path,headers=authenticated());assert response.status_code==200,path
    assert 'text/html' not in response.headers.get('content-type','')
assert client.get('/contextforge/api/tools',headers=authenticated()).status_code==200
assert client.post('/contextforge/api/tools',headers=authenticated(),json={'name':'never-created'}).status_code==403
assert client.post('/contextforge/auth/login',headers={**authenticated(),'Origin':'https://evil.invalid'},json={'email':'admin@example.com','password':password}).status_code==403
only_bff={**headers,'Cookie':'bff_sid='+client.cookies.get('bff_sid')+'; bff_csrf='+client.cookies.get('bff_csrf')}
assert client.get('/contextforge/app/',headers=only_bff).status_code==403
assert client.get('/contextforge/app/',headers={**headers,'Cookie':'','X-Authenticated-User':'Administrator'}).status_code==403
print('React UI/BFF login/assets/tools, opaque Secure HttpOnly prefix cookies, origin/CSRF checks and ERP session gate passed')
client.close()
