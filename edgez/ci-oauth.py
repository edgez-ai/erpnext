"""Disposable, real HTTP OAuth and MCP acceptance; no real user/bank network."""
import base64,hashlib,json,re,secrets
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
import httpx
HOST={'Host':'ci.example.invalid','X-Forwarded-Proto':'https'}
RESOURCE='https://ci.example.invalid/mcp/erp'
ISSUER='https://ci.example.invalid/oauth/finance'
CLIENT='edgez-finance-chatgpt'
CALLBACK='https://chatgpt.com/connector_platform_oauth_redirect'


def message(r):
    r.raise_for_status()
    if 'application/json' in r.headers.get('content-type',''):
        return r.json()
    return [json.loads(x[5:].strip()) for x in r.text.splitlines() if x.startswith('data:')][-1]


def initialize(c,token=None):
    headers={'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-11-25'}
    if token:headers['Authorization']='Bearer '+token
    r=c.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':1,'method':'initialize','params':{
        'protocolVersion':'2025-11-25','capabilities':{},'clientInfo':{'name':'edgez-oauth-ci','version':'1.0'}}})
    return r,headers


with httpx.Client(base_url='http://frontend:8080',headers=HOST,trust_env=False,timeout=60) as user, httpx.Client(base_url='http://frontend:8080',headers=HOST,trust_env=False,timeout=60) as client:
    r,_=initialize(client);assert r.status_code==401 and 'resource_metadata=' in r.headers['www-authenticate']
    meta=client.get('/.well-known/oauth-authorization-server/oauth/finance').json()
    assert meta['issuer']==ISSUER and meta['code_challenge_methods_supported']==['S256']
    assert meta['authorization_response_iss_parameter_supported']
    assert client.get('/.well-known/oauth-protected-resource/mcp/erp').json()['resource']==RESOURCE
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    params={'client_id':CLIENT,'redirect_uri':CALLBACK,'response_type':'code','scope':'finance.read',
        'state':'isolated-csrf-state','resource':RESOURCE,'code_challenge':challenge,'code_challenge_method':'S256'}
    assert user.get('/oauth/finance/authorize',params=params).status_code==302
    for bad in ({'resource':'https://evil.invalid/mcp'},{'scope':'all'},{'redirect_uri':'https://evil.invalid/cb'},{'code_challenge_method':'plain'}):
        assert user.get('/oauth/finance/authorize',params={**params,**bad}).status_code==400
    password=Path('/run/erpnext-secrets/admin_password').read_text().strip()
    assert user.post('/api/method/login',data={'usr':'Administrator','pwd':password}).status_code==200
    r=user.get('/oauth/finance/authorize',params=params);assert r.status_code==200
    csrf=re.search(r'name="csrf_token" value="([^"]+)"',r.text).group(1)
    assert 'No HR, payments' in r.text and '30 days' in r.text
    policy=r.headers['content-security-policy']
    assert "form-action 'self' "+CALLBACK in policy
    Path('/tmp/edgez-browser-policy').mkdir(exist_ok=True)
    Path('/tmp/edgez-browser-policy/policy.json').write_text(json.dumps({'policy':policy,'callback':CALLBACK}))
    bad=user.post('/oauth/finance/approve',params=params,data={'csrf_token':'wrong'})
    assert bad.status_code in (400,403)
    r=user.post('/oauth/finance/approve',params=params,data={'csrf_token':csrf})
    assert r.status_code==302,('consent',r.status_code)
    q=parse_qs(urlsplit(r.headers['location']).query)
    assert q['iss']==[ISSUER] and q['state']==[params['state']]
    data={'client_id':CLIENT,'grant_type':'authorization_code','code':q['code'][0],
        'redirect_uri':CALLBACK,'code_verifier':verifier,'resource':RESOURCE}
    for bad in ({'code_verifier':'bad-verifier'},{'resource':'https://evil.invalid/mcp'},{'redirect_uri':'https://evil.invalid/callback'}):
        assert client.post('/oauth/finance/token',data={**data,**bad}).status_code==400
    r=client.post('/oauth/finance/token',data=data);assert r.status_code==200,('token',r.status_code,r.json().get('error'))
    tokens=r.json();assert tokens['scope']=='finance.read' and tokens['resource']==RESOURCE and tokens['expires_in']==3600
    assert client.post('/oauth/finance/token',data=data).status_code==400  # code replay
    token=tokens['access_token']
    for path in ('/api/resource/User','/api/resource/Salary Slip','/api/method/edgez_control.ai.list_invoices','/api/v2/mcp','/contextforge/app/'):
        assert client.get(path,headers={'Authorization':'Bearer '+token}).status_code in (401,403),path
    # The validation response cannot leak the private gateway credential via the public frontend.
    raw=client.get('/api/method/edgez_control.oauth.authorize_mcp',headers={'X-ContextForge-Key':'Bearer '+token})
    assert raw.status_code==204 and 'x-edgez-mcp-authorization' not in raw.headers
    r,headers=initialize(client,token);assert r.status_code==200 and 'result' in message(r)
    if r.headers.get('mcp-session-id'):headers['Mcp-Session-Id']=r.headers['mcp-session-id']
    client.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','method':'notifications/initialized'})
    listed=message(client.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':2,'method':'tools/list','params':{}}))['result']['tools']
    assert {t['name'] for t in listed}=={'get-invoice','list-invoices','list-bank-transactions'}
    assert all(t['annotations']['readOnlyHint'] and not t['annotations']['destructiveHint'] for t in listed)
    schemes=[{'type':'oauth2','scopes':['finance.read']}]
    assert all(t['securitySchemes']==schemes and t['_meta']['securitySchemes']==schemes for t in listed)
    unauth=client.post('/mcp/erp',headers={'Accept':'application/json, text/event-stream'},json={
        'jsonrpc':'2.0','id':99,'method':'tools/call','params':{'name':'list-bank-transactions','arguments':{'limit':1}}})
    linking=message(unauth)['result']
    assert linking['isError'] and linking['_meta']['mcp/www_authenticate'][0].startswith('Bearer resource_metadata=')
    assert 'Connect EdgeZ Finance' in linking['content'][0]['text'] and 'structuredContent' not in linking
    for name in ('list-invoices','list-bank-transactions'):
        read=message(client.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':name,'arguments':{'limit':1}}}))
        assert not read.get('error') and not read['result'].get('isError'),name
    # Parallel requests must not exhaust the ERP workers that handle the
    # gateway's REST callbacks. Busy read results are explicitly retryable.
    from concurrent.futures import ThreadPoolExecutor
    def parallel(index):
        r=client.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':100+index,'method':'tools/call',
            'params':{'name':'list-invoices','arguments':{'limit':1}}})
        assert r.status_code==200
        result=message(r)['result']
        if result.get('isError'):assert result['_meta']['edgez/retryAfterSeconds']==1
        return not result.get('isError')
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(parallel,range(8)))
        assert any(results)
    denied=message(client.post('/mcp/erp',headers=headers,json={'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'delete_document','arguments':{}}}))
    assert denied.get('error') or denied.get('result',{}).get('isError')
    client.delete('/mcp/erp',headers=headers)
    refresh={'client_id':CLIENT,'grant_type':'refresh_token','refresh_token':tokens['refresh_token'],'resource':RESOURCE}
    assert client.post('/oauth/finance/token',data={**refresh,'scope':'all'}).status_code==400
    r=client.post('/oauth/finance/token',data=refresh);assert r.status_code==200,('refresh',r.status_code,r.json().get('error'))
    renewed=r.json();assert renewed['refresh_token']!=tokens['refresh_token'] and renewed['access_token']!=token
    assert initialize(client,token)[0].status_code==401
    assert initialize(client,renewed['access_token'])[0].status_code==200
    # Explicit revocation and refresh-token replay both terminate access.
    assert client.post('/oauth/finance/revoke',data={'client_id':CLIENT,'token':renewed['access_token']}).status_code==200
    assert initialize(client,renewed['access_token'])[0].status_code==401
    assert client.post('/oauth/finance/token',data=refresh).status_code==400
    assert client.post('/oauth/finance/token',data={**refresh,'refresh_token':renewed['refresh_token']}).status_code==400
    # A separate active grant proves replay detection itself revokes the family.
    r=user.post('/oauth/finance/approve',params=params,data={'csrf_token':csrf})
    assert r.status_code==302
    newcode=parse_qs(urlsplit(r.headers['location']).query)['code'][0]
    second=client.post('/oauth/finance/token',data={**data,'code':newcode}).json()
    second_request={**refresh,'refresh_token':second['refresh_token']}
    rotated=client.post('/oauth/finance/token',data=second_request)
    assert rotated.status_code==200
    rotated=rotated.json()
    assert client.post('/oauth/finance/token',data=second_request).status_code==400
    assert initialize(client,rotated['access_token'])[0].status_code==401
    assert client.post('/oauth/finance/token',data={**refresh,'refresh_token':rotated['refresh_token']}).status_code==400
print('OAuth/MCP acceptance passed: login+CSRF consent, S256, bound client/redirect/resource/scope, code replay, rotation/revocation, generic ERP/HR/admin denial, exactly three read tools')
