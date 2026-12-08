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
    assert {t['name'] for t in listed}=={'get-invoice','list-invoices','list-bank-transactions','show-bank-transactions','widget-bank-transaction','finance-transactions','find-invoice-matches','widget-invoice-matches','widget-prepare-bank-match','widget-apply-bank-match'}
    private=next(t for t in listed if t['name']=='widget-bank-transaction')
    assert private['_meta']['ui']['visibility']==['app'] and private['_meta']['openai/visibility']=='private'
    assert all(not t['annotations']['destructiveHint'] for t in listed)
    assert {t['name'] for t in listed if not t['annotations']['readOnlyHint']}=={'widget-prepare-bank-match','widget-apply-bank-match'}
    schemes=[{'type':'oauth2','scopes':['finance.read']}]
    assert all(t['securitySchemes']==t['_meta']['securitySchemes'] for t in listed)
    assert all(t['securitySchemes']==schemes for t in listed if t['name'] not in {'widget-invoice-matches','widget-prepare-bank-match','widget-apply-bank-match'})
    def widget_call(method,params,auth=headers):
        return client.post('/mcp/erp',headers=auth,json={'jsonrpc':'2.0','id':80,'method':method,'params':params})
    resources=message(widget_call('resources/list',{}))['result']['resources']
    assert len(resources)==1
    resource_uri=resources[0]['uri']
    contents=message(widget_call('resources/read',{'uri':resource_uri}))['result']['contents'][0]
    assert 'Bank transaction details' in contents['text'] and 'widget-bank-transaction' in contents['text']
    assert contents['_meta']['ui']['csp']=={'connectDomains':[],'resourceDomains':[]}
    assert widget_call('resources/read',{'uri':resource_uri},{}).status_code==401
    assert 'error' in message(widget_call('resources/read',{'uri':'file:///etc/passwd'}))
    render=message(widget_call('tools/call',{'name':'show-bank-transactions','arguments':{'names':['ACC-BTN-2026-00001']}}))['result']
    assert render['structuredContent']['transaction_ids']==['ACC-BTN-2026-00001']
    assert 'edgez/transaction' not in render.get('_meta',{})
    missing=message(widget_call('tools/call',{'name':'widget-bank-transaction','arguments':{'name':'ACC-BTN-1900-missing'}}))['result']
    assert missing['isError'] and '_meta' not in missing and 'structuredContent' not in missing
    fixture=user.get('/api/resource/Bank Transaction',params={'fields':json.dumps(['name']),
        'filters':json.dumps({'description':'SYNTHETIC-WIDGET-PRIVATE-DETAIL'})})
    fixture.raise_for_status()
    fixture_id=fixture.json()['data'][0]['name']
    private_result=message(widget_call('tools/call',{'name':'widget-bank-transaction','arguments':{'name':fixture_id}}))['result']
    assert private_result.get('isError') is not True
    assert private_result['content']==[] and 'structuredContent' not in private_result
    assert private_result['_meta']['edgez/transaction']['description']=='SYNTHETIC-WIDGET-PRIVATE-DETAIL'
    assert private_result['_meta']['edgez/transaction']['bank_party_account_number']=='SYNTHETIC-PRIVATE-ACCOUNT'
    assert private_result['_meta']['edgez/transaction']['erp_url']=='https://ci.example.invalid/desk/bank-transaction/'+fixture_id
    no_write=message(widget_call('tools/call',{'name':'widget-apply-bank-match','arguments':{'preview_id':'a'*48,'confirmed':True}}))['result']
    assert no_write['isError'] and 'finance.reconcile' in no_write['_meta']['mcp/www_authenticate'][0]
    no_search=message(widget_call('tools/call',{'name':'widget-invoice-matches','arguments':{'name':fixture_id}}))['result']
    assert no_search['isError'] and 'finance.reconcile' in no_search['_meta']['mcp/www_authenticate'][0]
    compatible=message(widget_call('tools/call',{'name':'list-bank-transactions','arguments':{'date_from':'2026-01-01','date_to':'2026-01-31','limit':100}}))['result']
    assert not compatible.get('isError')
    assert fixture_id in compatible['structuredContent']['transaction_links']
    assert compatible['structuredContent']['transaction_links'][fixture_id].startswith('https://chatgpt.com/plugins/')
    assert 'SYNTHETIC-WIDGET-PRIVATE-DETAIL' not in json.dumps({k:v for k,v in private_result.items() if k!='_meta'})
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
    assert client.post('/oauth/finance/token',data={**refresh,'scope':'finance.read finance.reconcile'}).status_code==400
    r=client.post('/oauth/finance/token',data=refresh);assert r.status_code==200,('refresh',r.status_code,r.json().get('error'))
    renewed=r.json();assert renewed['refresh_token']!=tokens['refresh_token'] and renewed['access_token']!=token
    assert initialize(client,token)[0].status_code==401
    assert initialize(client,renewed['access_token'])[0].status_code==200
    # Explicit revocation and refresh-token replay both terminate access.
    assert client.post('/oauth/finance/revoke',data={'client_id':CLIENT,'token':renewed['access_token']}).status_code==200
    assert initialize(client,renewed['access_token'])[0].status_code==401
    revoked=widget_call('tools/call',{'name':'widget-bank-transaction','arguments':{'name':'ACC-BTN-2026-00001'}},
        {'Authorization':'Bearer '+renewed['access_token']})
    assert message(revoked)['result']['isError'] and 'mcp/www_authenticate' in message(revoked)['result']['_meta']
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
    # New consent, not refresh escalation, is required for matching.
    full={**params,'scope':'finance.read finance.reconcile'}
    consent=user.get('/oauth/finance/authorize',params=full)
    assert consent.status_code==200 and 'Allow matching and draft payments' in consent.text
    approved=user.post('/oauth/finance/approve',params=full,data={'csrf_token':csrf})
    assert approved.status_code==302
    code=parse_qs(urlsplit(approved.headers['location']).query)['code'][0]
    issued=client.post('/oauth/finance/token',data={**data,'code':code})
    assert issued.status_code==200
    matching_token=issued.json()
    assert set(matching_token['scope'].split())=={'finance.read','finance.reconcile'}
    assert client.post('/oauth/finance/token',data={**refresh,'refresh_token':matching_token['refresh_token'],'scope':'finance.read'}).status_code==400
    allowed=message(widget_call('tools/call',{'name':'widget-invoice-matches','arguments':{'name':fixture_id}},
        {'Authorization':'Bearer '+matching_token['access_token']}))['result']
    assert not allowed.get('isError') and allowed['content']==[] and 'structuredContent' not in allowed
    assert allowed['_meta']['edgez/matching']['matching_enabled']
    assert client.post('/oauth/finance/revoke',data={'client_id':CLIENT,'token':matching_token['access_token']}).status_code==200
print('OAuth/MCP acceptance passed: login+CSRF consent, S256, bound client/redirect/resource/scope, code replay, rotation/revocation, generic ERP/HR/admin denial, three model-data tools plus private transaction viewer, component-only detail and authenticated resources')
