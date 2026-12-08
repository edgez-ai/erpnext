"""OAuthlib authorization-code/PKCE boundary for exactly the finance MCP resource.

These opaque tokens exist only in the EdgeZ tables, never Frappe's general OAuth
Bearer Token table. They cannot authenticate ERP APIs or the native Frappe MCP.
Only SHA-256 digests of codes/access/refresh tokens are persisted.
"""
from datetime import timedelta
from hashlib import sha256
from html import escape
import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import frappe
from frappe.sessions import get_csrf_token
from frappe.utils import get_datetime, now_datetime
from oauthlib.oauth2 import RequestValidator, Server, OAuth2Error
from werkzeug.wrappers import Response

CLIENT = 'edgez-finance-chatgpt'
SCOPE = 'finance.read'
RECONCILE_SCOPE = 'finance.reconcile'
SCOPES = {SCOPE,RECONCILE_SCOPE}
CALLBACK = 'https://chatgpt.com/connector_platform_oauth_redirect'
GRANT = 'EdgeZ OAuth Grant'
REFRESH = 'EdgeZ OAuth Refresh'


def origin():
    value = str(frappe.conf.host_name or '').rstrip('/')
    u = urlsplit(value)
    if u.scheme != 'https' or not u.hostname or u.path or u.query or u.fragment or u.username or u.password:
        raise ValueError('Configure the canonical ERP HTTPS origin')
    return value


def resource():
    return origin() + '/mcp/erp'


def issuer():
    return origin() + '/oauth/finance'


def digest(value):
    return sha256(value.encode()).hexdigest()


def permitted(user):
    settings = frappe.get_single('EdgeZ Control Settings')
    return bool(user != 'Guest' and frappe.db.get_value('User', user, 'enabled')
        and settings.ai_company
        and frappe.has_permission('Company', 'read', doc=settings.ai_company, user=user))


def granted_scopes(value):
    values=set(str(value or '').split())
    return values if SCOPE in values and values<=SCOPES else set()


def response(value, status=200, headers=None):
    return Response(json.dumps(value), status=status, content_type='application/json',
        headers={'Cache-Control':'no-store','Pragma':'no-cache',**(headers or {})})


def error(code='invalid_request', status=400):
    return response({'error':code}, status)


def params():
    r = frappe.request
    result = {}
    for source in (r.args, r.form):
        for name in source:
            if name in result or len(source.getlist(name)) != 1:
                raise ValueError('Duplicate OAuth parameter')
            value = source[name]
            if len(value) > 2048:
                raise ValueError('Oversized OAuth parameter')
            result[name] = value
    return result


def bound(p):
    return p.get('client_id') == CLIENT and p.get('resource') == resource()


def authorization_params():
    p = params()
    if (not bound(p) or p.get('redirect_uri') != CALLBACK or p.get('response_type') != 'code'
        or not granted_scopes(p.get('scope', SCOPE)) or p.get('code_challenge_method') != 'S256'
        or not re.fullmatch(r'[A-Za-z0-9_-]{43}', p.get('code_challenge',''))
        or not p.get('state')):
        raise ValueError('Unsupported OAuth request')
    return p


def redirect(uri):
    u = urlsplit(uri)
    # Only the single pre-registered ChatGPT callback is allowed.
    if urlunsplit((u.scheme,u.netloc,u.path,'','')) != CALLBACK:
        raise ValueError('Invalid callback')
    query = [(k,v) for k,v in parse_qsl(u.query,keep_blank_values=True) if k != 'iss']
    query.append(('iss',issuer()))
    return Response(status=302,headers={'Location':urlunsplit((u.scheme,u.netloc,u.path,urlencode(query),'')),
        'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})


def lookup(field, value, lock=False):
    if field not in ('code_hash','token_hash') or not isinstance(value,str) or not 1 <= len(value) <= 256:
        return None
    rows = frappe.db.sql('SELECT * FROM `tabEdgeZ OAuth Grant` WHERE `'+field+'`=%s'+(' FOR UPDATE' if lock else ''), (digest(value),),as_dict=True)
    return frappe.get_doc({'doctype':GRANT,**rows[0]}) if rows else None


class Validator(RequestValidator):
    def validate_client_id(self, client_id, request, *args, **kwargs):
        if client_id != CLIENT:
            return False
        request.client = SimpleNamespace(client_id=CLIENT)
        return True

    def authenticate_client_id(self, client_id, request, *args, **kwargs):
        return self.validate_client_id(client_id,request)

    def client_authentication_required(self, request, *args, **kwargs):
        return False  # Pre-registered public client; mandatory S256 PKCE.

    def validate_redirect_uri(self, client_id, redirect_uri, request, *args, **kwargs):
        return client_id == CLIENT and redirect_uri == CALLBACK

    def get_default_redirect_uri(self, client_id, request, *args, **kwargs):
        return CALLBACK

    def validate_response_type(self, client_id, response_type, client, request, *args, **kwargs):
        return client_id == CLIENT and response_type == 'code'

    def get_default_scopes(self, client_id, request, *args, **kwargs):
        return [SCOPE]

    def validate_scopes(self, client_id, scopes, client, request, *args, **kwargs):
        return client_id == CLIENT and bool(granted_scopes(' '.join(scopes)))

    def is_pkce_required(self, client_id, request):
        return True

    def save_authorization_code(self, client_id, code, request, *args, **kwargs):
        assert permitted(request.user)
        frappe.get_doc({'doctype':GRANT,'user':request.user,'client_id':CLIENT,'resource':resource(),
            'scope':' '.join(sorted(request.scopes)),'company':frappe.get_single('EdgeZ Control Settings').ai_company,'redirect_uri':request.redirect_uri,'code_hash':digest(code['code']),
            'code_challenge':request.code_challenge,'code_until':now_datetime()+timedelta(minutes=5),
            'status':'Code','refresh_until':now_datetime()+timedelta(days=30)}).insert(ignore_permissions=True)

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        grant = lookup('code_hash',code,lock=True)
        if (not grant or grant.status != 'Code' or grant.client_id != client_id
            or grant.resource != resource() or grant.company != frappe.get_single('EdgeZ Control Settings').ai_company
            or get_datetime(grant.code_until) <= now_datetime() or not permitted(grant.user)):
            return False
        request.user,request.scopes,request.edgez_grant = grant.user,grant.scope.split(),grant.name
        return True

    def get_code_challenge(self, code, request):
        grant = lookup('code_hash',code)
        return grant.code_challenge if grant else None

    def get_code_challenge_method(self, code, request):
        return 'S256'

    def confirm_redirect_uri(self, client_id, code, redirect_uri, client, *args, **kwargs):
        grant = lookup('code_hash',code)
        return bool(grant and grant.client_id == client_id and grant.redirect_uri == redirect_uri == CALLBACK)

    def invalidate_authorization_code(self, client_id, code, request, *args, **kwargs):
        # save_bearer_token transitions Code -> Active in this same locked transaction.
        pass

    def validate_user(self, username, password, client, request, *args, **kwargs):
        return False

    def validate_grant_type(self, client_id, grant_type, client, request, *args, **kwargs):
        return client_id == CLIENT and grant_type in ('authorization_code','refresh_token')

    def validate_refresh_token(self, refresh_token, client, request, *args, **kwargs):
        if not isinstance(refresh_token,str) or len(refresh_token) > 256:
            return False
        # All exchanges lock the grant before checking/changing the refresh row.
        name = frappe.db.get_value(REFRESH,{'token_hash':digest(refresh_token)},'grant')
        if not name:
            return False
        locked = frappe.db.sql('SELECT * FROM `tabEdgeZ OAuth Grant` WHERE name=%s FOR UPDATE',(name,),as_dict=True)
        grant = frappe.get_doc({'doctype':GRANT,**locked[0]})
        rows = frappe.db.sql('SELECT name,used FROM `tabEdgeZ OAuth Refresh` WHERE token_hash=%s FOR UPDATE',(digest(refresh_token),),as_dict=True)
        row = rows[0]
        if row.used:
            grant.status = 'Revoked';grant.save(ignore_permissions=True)
            return False  # Replay revokes the whole consent grant.
        if (grant.status != 'Active' or grant.client_id != request.client_id
            or grant.resource != resource() or grant.company != frappe.get_single('EdgeZ Control Settings').ai_company
            or get_datetime(grant.refresh_until) <= now_datetime() or not permitted(grant.user)):
            return False
        # OAuthlib accepts scope subsets without calling is_within_original_scope.
        # This store binds one active access token to the consent grant, so reject
        # both widening and narrowing rather than issuing a misleading token.
        if request.scope and set(request.scope.split())!=set(grant.scope.split()):
            from oauthlib.oauth2.rfc6749.errors import InvalidScopeError
            raise InvalidScopeError(request=request)
        request.user,request.edgez_grant = grant.user,grant.name
        request.edgez_refresh = row.name
        return True

    def get_original_scopes(self, refresh_token, request, *args, **kwargs):
        return frappe.get_doc(GRANT,request.edgez_grant).scope.split()

    def is_within_original_scope(self, request_scopes, refresh_token, request, *args, **kwargs):
        # A grant has one active access-token hash. Do not claim a downscoped
        # token while retaining broader authority in its persisted grant row.
        return set(request_scopes)==set(self.get_original_scopes(refresh_token,request))

    def save_bearer_token(self, token, request, *args, **kwargs):
        grant = frappe.get_doc(GRANT,request.edgez_grant)
        assert permitted(grant.user) and grant.resource == resource()
        if getattr(request,'edgez_refresh',None):
            frappe.db.set_value(REFRESH,request.edgez_refresh,'used',1)
        grant.status,grant.token_hash = 'Active',digest(token['access_token'])
        grant.token_until = now_datetime()+timedelta(seconds=token['expires_in'])
        grant.save(ignore_permissions=True)
        frappe.get_doc({'doctype':REFRESH,'grant':grant.name,'token_hash':digest(token['refresh_token'])}).insert(ignore_permissions=True)


def server():
    return Server(Validator(),token_expires_in=3600)


@frappe.whitelist(allow_guest=True,methods=['GET'])
def metadata():
    return response({'issuer':issuer(),'authorization_endpoint':issuer()+'/authorize','token_endpoint':issuer()+'/token',
        'revocation_endpoint':issuer()+'/revoke','response_types_supported':['code'],
        'grant_types_supported':['authorization_code','refresh_token'],'scopes_supported':sorted(SCOPES),
        'code_challenge_methods_supported':['S256'],'token_endpoint_auth_methods_supported':['none'],
        'authorization_response_iss_parameter_supported':True})


@frappe.whitelist(allow_guest=True,methods=['GET'])
def protected_resource():
    return response({'resource':resource(),'authorization_servers':[issuer()],'scopes_supported':sorted(SCOPES),
        'bearer_methods_supported':['header']})


@frappe.whitelist(allow_guest=True,methods=['GET'])
def authorize(**kwargs):
    try:
        p = authorization_params()
        if frappe.session.user == 'Guest':
            return Response(status=302,headers={'Location':'/login?'+urlencode({'redirect-to':issuer()+'/authorize?'+urlencode(p)}),'Cache-Control':'no-store'})
        if not permitted(frappe.session.user):
            return error('access_denied',403)
        # OAuthlib validates the client, registered redirect, scope and code flow.
        server().validate_authorization_request(frappe.request.url,'GET',None,dict(frappe.request.headers))
        action = '/oauth/finance/approve?'+urlencode(p)
        deny = CALLBACK+'?'+urlencode({'error':'access_denied','state':p['state'],'iss':issuer()})
        company = frappe.get_single('EdgeZ Control Settings').ai_company
        writing=RECONCILE_SCOPE in granted_scopes(p.get('scope',SCOPE))
        summary=('Read invoices, customers/suppliers and bank transactions; create draft payments and reconcile existing posted vouchers, subject to your ERP permissions.' if writing else 'Allow read-only sales invoices and imported bank transactions')
        exclusions=('No money transfers, automatic payment submission, HR or gateway administration.' if writing else 'No HR, payments, accounting writes or gateway administration.')
        html = '<h1>Connect EdgeZ Finance to ChatGPT?</h1><p>'+escape(summary)+' for '+escape(company)+'.</p><p>'+escape(exclusions)+' Access lasts up to 30 days and can be revoked.</p><form method="post" action="'+escape(action,quote=True)+'"><input type="hidden" name="csrf_token" value="'+escape(get_csrf_token(),quote=True)+'"><button type="submit">'+('Allow matching and draft payments' if writing else 'Allow read-only access')+'</button></form><p><a href="'+escape(deny,quote=True)+'">Deny</a></p>'
        return Response('<!doctype html><meta charset="utf-8"><title>EdgeZ Finance consent</title>'+html,content_type='text/html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; form-action 'self' "+CALLBACK+"; frame-ancestors 'none'; base-uri 'none'",'X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'})
    except (ValueError,OAuth2Error):
        return error()


@frappe.whitelist(methods=['POST'])
def approve(**kwargs):
    try:
        p=authorization_params()
        if not permitted(frappe.session.user):
            return error('access_denied',403)
        headers,body,status = server().create_authorization_response(frappe.request.url,'POST',
            frappe.request.get_data(as_text=True),dict(frappe.request.headers),scopes=sorted(granted_scopes(p.get('scope',SCOPE))),credentials={'user':frappe.session.user})
        return redirect(headers['Location'])
    except (ValueError,OAuth2Error,KeyError):
        return error()


@frappe.whitelist(allow_guest=True,methods=['POST'])
def token(**kwargs):
    try:
        p = params()
        if p.get('grant_type') not in ('authorization_code','refresh_token'):
            return error('unsupported_grant_type')
        if not bound(p) or frappe.request.mimetype != 'application/x-www-form-urlencoded':
            return error()
        headers,body,status = server().create_token_response(frappe.request.url,'POST',urlencode(p),dict(frappe.request.headers))
        data = json.loads(body)
        if status == 200:
            data['resource'] = resource()
        return response(data,status)
    except (ValueError,OAuth2Error):
        return error()


@frappe.whitelist(allow_guest=True,methods=['POST'])
def revoke(**kwargs):
    try:
        p = params()
        if p.get('client_id') != CLIENT:
            return error('invalid_client')
        grant = lookup('token_hash',p.get('token',''),lock=True)
        if not grant:
            row = frappe.db.get_value(REFRESH,{'token_hash':digest(p.get('token',''))},'grant')
            if row:
                locked=frappe.db.sql('SELECT * FROM `tabEdgeZ OAuth Grant` WHERE name=%s FOR UPDATE',(row,),as_dict=True)
                grant = frappe.get_doc({'doctype':GRANT,**locked[0]})
        if grant and grant.client_id == CLIENT:
            grant.status='Revoked';grant.save(ignore_permissions=True)
        return response({})
    except ValueError:
        return error()


def active_grant():
    """Validate the existing finance OAuth grant without requiring a gateway key."""
    value = frappe.get_request_header('X-ContextForge-Key') or ''
    if not value.startswith('Bearer '):
        return None,401
    grant = lookup('token_hash',value[7:])
    if (not grant or grant.status != 'Active' or grant.client_id != CLIENT or grant.resource != resource() or not granted_scopes(grant.scope)
        or get_datetime(grant.refresh_until) <= now_datetime()
        or get_datetime(grant.token_until) <= now_datetime()):
        return None,401
    if grant.company != frappe.get_single('EdgeZ Control Settings').ai_company or not permitted(grant.user):
        return None,403
    return grant,200


def connection():
    grant,status = active_grant()
    if status != 200:
        return None,status
    key = frappe.get_single('EdgeZ Control Settings').get_password('ai_gateway_token',raise_exception=False)
    return (key,200) if key else (None,503)


def challenge(required=SCOPE):
    return 'Bearer resource_metadata="'+origin()+'/.well-known/oauth-protected-resource/mcp/erp", scope="'+required+'"'


@frappe.whitelist(allow_guest=True,methods=['GET'])
def authorize_mcp():
    key,status = connection()
    if status != 200:
        return error('insufficient_permission' if status==403 else 'invalid_token',status)
    # Frontend hides this response header globally. Only its internal auth_request
    # captures it to reach the private gateway; it never reaches a public client.
    return Response(status=204,headers={'X-EdgeZ-MCP-Authorization':'Bearer '+key,'Cache-Control':'no-store'})


@frappe.whitelist(allow_guest=True,methods=['POST'])
def mcp(**kwargs):
    """Preserve ContextForge execution, adding the ChatGPT OAuth-linking contract.

    POST responses are finite JSON-RPC responses; GET SSE/DELETE remain on the
    native, independently authenticated gateway transport. No ERP cookies or
    OAuth access tokens are forwarded to ContextForge.
    """
    import requests
    from redis.exceptions import RedisError, LockError
    lease=None
    capability=None
    acquired=False
    try:
        payload = frappe.request.get_json(silent=True)
        if not isinstance(payload,dict) or payload.get('jsonrpc')!='2.0':
            return error('invalid_request')
        method = payload.get('method')
        if method not in ('initialize','ping','notifications/initialized','notifications/cancelled','tools/list','tools/call','resources/list','resources/read'):
            return response({'jsonrpc':'2.0','id':payload.get('id'),'error':{'code':-32601,'message':'Method not available'}})
        from edgez_control import finance_widget
        # Widget reads use the same OAuth grant, but never enter ContextForge's
        # inference/masking pipeline. The payload is component-only metadata.
        grant,status = active_grant()
        if status != 200:
            if status==401 and method=='tools/call':
                return response({'jsonrpc':'2.0','id':payload.get('id'),'result':{
                    'isError':True,'content':[{'type':'text','text':'Connect EdgeZ Finance to sign in and approve read-only invoice and bank access.'}],
                    '_meta':{'mcp/www_authenticate':[challenge()]}}})
            return response({'error':'insufficient_permission' if status==403 else 'authentication_required'},status,
                {'WWW-Authenticate':challenge()} if status==401 else {})
        if finance_widget.handles(method,payload.get('params')):
            return response(finance_widget.dispatch(payload,grant))
        from edgez_control import matching
        if matching.handles(method,payload.get('params')):
            return response(matching.dispatch(payload,grant))
        key,status = connection()
        if status != 200:
            return error('gateway_unavailable',503)
        names = {'list-invoices','get-invoice','list-bank-transactions'}
        if method=='tools/call' and (not isinstance(payload.get('params'),dict) or payload['params'].get('name') not in names):
            return response({'jsonrpc':'2.0','id':payload.get('id'),'result':{'isError':True,'content':[{'type':'text','text':'This connection supports only the registered read-only Finance tools.'}]}})
        if method=='tools/call':
            # Keep ERP workers available for ContextForge's REST callback into
            # ERP. Concurrent model calls fail fast rather than occupying every
            # worker while waiting on that same backend.
            lease=frappe.cache.lock('edgez-finance-mcp-call',timeout=120)
            acquired=lease.acquire(blocking=False)
            if not acquired:
                return response({'jsonrpc':'2.0','id':payload.get('id'),'result':{'isError':True,
                    'content':[{'type':'text','text':'Finance read is busy. Retry this read sequentially.'}],
                    '_meta':{'edgez/retryAfterSeconds':1}}})
        headers = {'Authorization':'Bearer '+key,'Accept':'application/json, text/event-stream','Content-Type':'application/json'}
        if method=='tools/call':
            from edgez_control import finance_identity
            capability=finance_identity.issue(grant,payload['params']['name'],payload['params'].get('arguments',{}))
            headers[finance_identity.HEADER]=capability
        for name in ('Mcp-Session-Id','MCP-Protocol-Version'):
            value=frappe.get_request_header(name)
            if value:headers[name]=value
        with requests.Session() as session:
            session.trust_env=False
            result=session.post('http://contextforge:4444/servers/0272fa0fa3fd5e64b42898a53615960c/mcp/',
                json=payload,headers=headers,timeout=(5,90),allow_redirects=False)
        if result.status_code==202 and not result.content:
            return Response(status=202,headers={'Cache-Control':'no-store'})
        if result.status_code!=200:
            return response({'error':'gateway_unavailable'},502)
        if 'application/json' in result.headers.get('Content-Type',''):
            data=result.json()
        else:
            events=[json.loads(line[5:].strip()) for line in result.text.splitlines() if line.startswith('data:')]
            responses=[event for event in events if event.get('id')==payload.get('id') and ('result' in event or 'error' in event)]
            if len(responses)!=1:return response({'error':'invalid_gateway_response'},502)
            data=responses[0]
        if not isinstance(data,dict) or data.get('jsonrpc')!='2.0' or data.get('id')!=payload.get('id'):
            return response({'error':'invalid_gateway_response'},502)
        if method=='tools/list' and 'result' in data:
            tools=data['result']['tools']
            if {t['name'] for t in tools}!=names:return response({'error':'unexpected_gateway_tools'},502)
            tools.extend(finance_widget.tools())
            tools.extend(matching.tools())
            for tool in tools:
                required=[SCOPE,RECONCILE_SCOPE] if tool['name'] in matching.SCOPED else [SCOPE]
                schemes=[{'type':'oauth2','scopes':required}]
                tool['securitySchemes']=schemes
                tool.setdefault('_meta',{})['securitySchemes']=schemes
        if method=='initialize' and isinstance(data.get('result'),dict):
            data['result'].setdefault('capabilities',{})['resources']={}
        if method=='tools/call' and payload['params']['name']=='list-bank-transactions':
            finance_widget.add_list_links(data.get('result'))
        outgoing={}
        if result.headers.get('Mcp-Session-Id'):outgoing['Mcp-Session-Id']=result.headers['Mcp-Session-Id']
        return response(data,headers=outgoing)
    except (ValueError,KeyError,TypeError,requests.RequestException,RedisError):
        return response({'error':'gateway_unavailable'},502)
    finally:
        if capability:
            finance_identity.discard(capability)
        if acquired:
            try:lease.release()
            except RedisError:pass
