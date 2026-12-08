"""One-use, exact-query delegation for the trusted ContextForge REST callback.

No OAuth token, user identifier or company data is forwarded to the gateway.
An opaque 90-second capability resolves only inside the ERP site's Redis.
Missing/dropped/replayed context fails closed instead of using a shared user.
"""
import secrets
import re

import frappe

# Existing platform allowlisted application-credential header, on the three
# fixed REST callback routes only. This value is a one-use capability, NEVER
# the ContextForge management key or the user's OAuth bearer token. MCP ingress
# separately overwrites this header with its verified application bearer.
HEADER='X-ContextForge-Key'
PREFIX='edgez-finance-context:'
METHODS={'list-invoices','get-invoice','list-bank-transactions'}


def arguments(method,value):
    args={k:v for k,v in dict(value or {}).items() if k!='cmd'}
    if method=='get-invoice':
        if set(args)!={'name'} or not isinstance(args['name'],str) or not 1<=len(args['name'])<=140:
            raise frappe.PermissionError('Invalid finance read')
        return args
    if set(args)-{'date_from','date_to','limit','offset'}:
        raise frappe.PermissionError('Invalid finance read')
    from edgez_control.ai import window
    start,end,size,skip=window(**args)
    return {'date_from':start,'date_to':end,'limit':size,'offset':skip}


def issue(grant,method,args):
    if method not in METHODS:
        raise frappe.PermissionError('Invalid finance read')
    value=secrets.token_urlsafe(32)
    frappe.cache.set_value(PREFIX+value,{'grant':grant.name,'method':method,
        'arguments':arguments(method,args)},expires_in_sec=90)
    return value


def discard(value):
    frappe.cache.delete_value(PREFIX+value)


def consume(value,method,args):
    from edgez_control.oauth import GRANT,CLIENT,resource,permitted,granted_scopes
    from frappe.utils import get_datetime,now_datetime
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}',value):
        raise frappe.AuthenticationError('Finance user context required')
    lease=frappe.cache.lock(PREFIX+'lock:'+value,timeout=5)
    if not lease.acquire(blocking=False):
        raise frappe.AuthenticationError('Finance user context unavailable')
    try:
        context=frappe.cache.get_value(PREFIX+value)
        discard(value)
    finally:lease.release()
    if (not context or context['method']!=method or context['arguments']!=arguments(method,args)):
        raise frappe.AuthenticationError('Invalid finance user context')
    grant=frappe.get_doc(GRANT,context['grant'])
    if (grant.status!='Active' or grant.client_id!=CLIENT or grant.resource!=resource()
        or not granted_scopes(grant.scope) or get_datetime(grant.token_until)<=now_datetime()
        or get_datetime(grant.refresh_until)<=now_datetime() or not permitted(grant.user)
        or grant.company!=frappe.get_single('EdgeZ Control Settings').ai_company):
        raise frappe.AuthenticationError('Finance user context expired')
    return grant
