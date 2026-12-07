"""Disposable CI: native UI, ERP session gate, cookies, CSRF and assets."""
from html.parser import HTMLParser
import json
import re
from pathlib import Path
import time
import httpx

base = 'http://frontend:8080'
origin = 'https://ci.example.invalid'
client = httpx.Client(base_url=base, trust_env=False, timeout=30, follow_redirects=False)
headers = {'Host':'ci.example.invalid','X-Forwarded-Proto':'https','Origin':origin,'Accept':'text/html','Referer':origin+'/contextforge/admin/'}
for _ in range(60):
    try:
        if httpx.get('http://contextforge:4444/health',timeout=5).status_code == 200: break
    except httpx.HTTPError: pass
    time.sleep(2)
else: raise RuntimeError('Gateway failed to become ready')
assert client.get('/contextforge/admin',headers=headers).status_code == 403
assert client.get('/_edgez_contextforge_authorize',headers=headers).status_code == 404
r=client.post('/api/method/login',headers=headers,data={'usr':'Administrator','pwd':Path('/run/erpnext-secrets/admin_password').read_text().strip()})
assert r.status_code == 200
sid=client.cookies.get('sid')
assert sid and sid != 'Guest'
def authenticated():
    values={'sid':sid}
    for key in ('jwt_token','access_token','mcpgateway_csrf_token','mcpgateway_ui_hide_sections'):
        value=client.cookies.get(key)
        if value: values[key]=value
    return {**headers,'Cookie':'; '.join(k+'='+v for k,v in values.items())}
r=client.get('/contextforge/admin/login',headers=authenticated())
assert r.status_code == 200, "Native login page HTTP "+str(r.status_code)
assert "frame-ancestors 'self'" in r.headers.get('content-security-policy','')
assert 'SAMEORIGIN' in r.headers.get('x-frame-options','')
csrf=client.cookies.get('mcpgateway_csrf_token');assert csrf
password=json.loads(Path('/data/secrets.json').read_text())['PLATFORM_ADMIN_PASSWORD']
r=client.post('/contextforge/admin/login',headers={**authenticated(),'X-CSRF-Token':csrf},data={'email':'admin@example.com','password':password,'csrf_token':csrf})
assert r.status_code in (302,303),r.status_code
assert '/contextforge/admin' in r.headers['location'] and 'error=' not in r.headers['location']
jwt_cookie=next(c for c in client.cookies.jar if c.name=='jwt_token')
assert jwt_cookie.secure and jwt_cookie.path == '/contextforge'
assert any(k.lower()=='httponly' for k in jwt_cookie._rest)
r=client.get('/contextforge/admin/',headers=authenticated());assert r.status_code == 200, 'Admin home HTTP '+str(r.status_code)
# Store only disposable CI native administrator credentials through ERP's
# permission- and CSRF-protected settings method; verify the managed launch.
desk=client.get('/desk',headers=authenticated());assert desk.status_code==200
csrf_erp=re.search(r"frappe.csrf_token\s*=\s*[\"']([^\"']+)",desk.text).group(1)
h={**authenticated(),'X-Frappe-CSRF-Token':csrf_erp}
r=client.post('/api/method/frappe.client.set_value',headers=h,data={'doctype':'EdgeZ Control Settings','name':'EdgeZ Control Settings','fieldname':json.dumps({'gateway_admin_email':'admin@example.com','gateway_admin_password':password})})
assert r.status_code==200, 'Managed settings HTTP '+str(r.status_code)
client.cookies.delete('jwt_token')
r=client.post('/api/method/edgez_control.api.launch_contextforge',headers={**authenticated(),'X-Frappe-CSRF-Token':csrf_erp})
assert r.status_code==200, 'Managed launch HTTP '+str(r.status_code)
assert r.json()['message']=={'url':'/contextforge/admin/'}
assert password not in r.text
jwt_cookie=next(c for c in client.cookies.jar if c.name=='jwt_token')
assert jwt_cookie.secure and jwt_cookie.path=='/contextforge'
assert any(k.lower()=='httponly' for k in jwt_cookie._rest)
r=client.get('/contextforge/admin/',headers=authenticated());assert r.status_code==200
class Assets(HTMLParser):
    def __init__(self):super().__init__();self.urls=set()
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='script' and a.get('src'):self.urls.add(a['src'])
        if tag=='link' and a.get('rel')=='stylesheet' and a.get('href'):self.urls.add(a['href'])
assets=Assets();assets.feed(r.text)
local={u for u in assets.urls if u.startswith('/contextforge/static/')}
assert local,'Native UI static assets must honor the deployment prefix'
for path in local:
    response=client.get(path,headers=authenticated());assert response.status_code == 200,path+' HTTP '+str(response.status_code)
    assert 'text/html' not in response.headers.get('content-type','')
r=client.get('/contextforge/tools',headers=authenticated());assert r.status_code == 200
# A gateway browser session alone must never bypass the outer ERP role/session gate.
h={**headers,'Cookie':'jwt_token='+jwt_cookie.value}
assert client.get('/contextforge/admin',headers=h).status_code == 403
# A forged proxy identity must also be rejected without ERP session authorization.
assert client.get('/contextforge/admin',headers={**headers,'Cookie':'','X-Authenticated-User':'Administrator'}).status_code == 403
print('Native UI login/assets/tools, same-origin frame policy, Secure path-scoped cookies and ERP session gate passed')
client.close()
