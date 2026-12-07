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
        and 'System Manager' in frappe.get_roles(user) and settings.ai_company
        and frappe.has_permission('Company', 'read', doc=settings.ai_company, user=user))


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
        or p.get('scope', SCOPE) != SCOPE or p.get('code_challenge_method') != 'S256'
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
        return client_id == CLIENT and set(scopes) == {SCOPE}

    def is_pkce_required(self, client_id, request):
        return True

    def save_authorization_code(self, client_id, code, request, *args, **kwargs):
        assert permitted(request.user)
        frappe.get_doc({'doctype':GRANT,'user':request.user,'client_id':CLIENT,'resource':resource(),
            'scope':SCOPE,'company':frappe.get_single('EdgeZ Control Settings').ai_company,'redirect_uri':request.redirect_uri,'code_hash':digest(code['code']),
            'code_challenge':request.code_challenge,'code_until':now_datetime()+timedelta(minutes=5),
            'status':'Code','refresh_until':now_datetime()+timedelta(days=30)}).insert(ignore_permissions=True)

    def validate_code(self, client_id, code, client, request, *args, **kwargs):
        grant = lookup('code_hash',code,lock=True)
        if (not grant or grant.status != 'Code' or grant.client_id != client_id
            or grant.resource != resource() or grant.company != frappe.get_single('EdgeZ Control Settings').ai_company
            or get_datetime(grant.code_until) <= now_datetime() or not permitted(grant.user)):
            return False
        request.user,request.scopes,request.edgez_grant = grant.user,[SCOPE],grant.name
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
        request.user,request.edgez_grant = grant.user,grant.name
        request.edgez_refresh = row.name
        return True

    def get_original_scopes(self, refresh_token, request, *args, **kwargs):
        return [SCOPE]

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
        'grant_types_supported':['authorization_code','refresh_token'],'scopes_supported':[SCOPE],
        'code_challenge_methods_supported':['S256'],'token_endpoint_auth_methods_supported':['none'],
        'authorization_response_iss_parameter_supported':True})


@frappe.whitelist(allow_guest=True,methods=['GET'])
def protected_resource():
    return response({'resource':resource(),'authorization_servers':[issuer()],'scopes_supported':[SCOPE],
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
        html = '<h1>Connect EdgeZ Finance to ChatGPT?</h1><p>Allow read-only sales invoices and imported bank transactions for '+escape(company)+'.</p><p>No HR, payments, accounting writes or gateway administration. Access lasts up to 30 days and can be revoked.</p><form method="post" action="'+escape(action,quote=True)+'"><input type="hidden" name="csrf_token" value="'+escape(get_csrf_token(),quote=True)+'"><button type="submit">Allow read-only access</button></form><p><a href="'+escape(deny,quote=True)+'">Deny</a></p>'
        return Response('<!doctype html><meta charset="utf-8"><title>EdgeZ Finance consent</title>'+html,content_type='text/html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",'X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'})
    except (ValueError,OAuth2Error):
        return error()


@frappe.whitelist(methods=['POST'])
def approve(**kwargs):
    try:
        authorization_params()
        if not permitted(frappe.session.user):
            return error('access_denied',403)
        headers,body,status = server().create_authorization_response(frappe.request.url,'POST',
            frappe.request.get_data(as_text=True),dict(frappe.request.headers),scopes=[SCOPE],credentials={'user':frappe.session.user})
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


@frappe.whitelist(allow_guest=True,methods=['GET'])
def authorize_mcp():
    value = frappe.get_request_header('X-ContextForge-Key') or ''
    if not value.startswith('Bearer '):
        return error('invalid_token',401)
    grant = lookup('token_hash',value[7:])
    if (not grant or grant.status != 'Active' or grant.resource != resource() or grant.scope != SCOPE
        or grant.company != frappe.get_single('EdgeZ Control Settings').ai_company
        or get_datetime(grant.refresh_until) <= now_datetime()
        or get_datetime(grant.token_until) <= now_datetime() or not permitted(grant.user)):
        return error('invalid_token',401)
    key = frappe.get_single('EdgeZ Control Settings').get_password('ai_gateway_token',raise_exception=False)
    if not key:
        return error('temporarily_unavailable',503)
    # Frontend hides this response header globally. Only its internal auth_request
    # captures it to reach the private gateway; it never reaches a public client.
    return Response(status=204,headers={'X-EdgeZ-MCP-Authorization':'Bearer '+key,'Cache-Control':'no-store'})
