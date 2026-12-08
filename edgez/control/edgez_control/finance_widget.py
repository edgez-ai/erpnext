"""OAuth-bound transaction viewer. Never send detail payloads to any model.

Not whitelisted: reachable only through oauth.mcp after active_grant().
The host enforces app-only tool visibility; every invocation independently
checks the OAuth grant's user, ERP read permission and bank account company.
"""
from pathlib import Path
import json
import re

import frappe

URI = 'ui://edgez-finance/transactions-v3.html'
PREVIOUS_URIS = {'ui://edgez-finance/transactions-v1.html','ui://edgez-finance/transactions-v2.html'}
VIEW = 'show-bank-transactions'
DETAIL = 'widget-bank-transaction'
APP = 'finance-transactions'
PLUGIN = 'plugins_6b172470135c8191b6b83d123c11aeac'
FIELDS = ('name','date','currency','deposit','withdrawal','status','description',
          'reference_number','bank_account','allocated_amount','unallocated_amount',
          'bank_party_name','bank_party_account_number','bank_party_iban',
          'transaction_type','included_fee','excluded_fee')


def valid_name(value):
    return isinstance(value,str) and bool(re.fullmatch(r'ACC-BTN-[A-Za-z0-9._-]{1,120}',value))


def transaction_links(names):
    from urllib.parse import quote
    return {name:'https://chatgpt.com/plugins/'+PLUGIN+'/app/'+APP+'?path='+
        quote('/bank-transactions/'+name,safe='') for name in names if valid_name(name)}


def add_list_links(result):
    """Decorate already-masked public results, never fetch or unmask ERP data.

    Existing clients can link IDs without discovering an additional render tool.
    Only the fixed name field of an actual result item may become a URL.
    """
    if not isinstance(result,dict) or result.get('isError'):
        return
    candidates=[result.get('structuredContent')]
    for block in result.get('content',[]):
        if isinstance(block,dict) and block.get('type')=='text':
            try:candidates.append(json.loads(block.get('text','')))
            except (TypeError,ValueError):pass
    names=[]
    for candidate in candidates:
        if not isinstance(candidate,dict):continue
        for root in (candidate,candidate.get('message')):
            if not isinstance(root,dict) or not isinstance(root.get('items'),list):continue
            names.extend(row.get('name') for row in root['items'][:100] if isinstance(row,dict))
    if isinstance(result.get('structuredContent'),(dict,type(None))):
        result['structuredContent']={**(result.get('structuredContent') or {}),'transaction_links':transaction_links(names)}


def tools():
    annotations={'readOnlyHint':True,'destructiveHint':False,'idempotentHint':True,'openWorldHint':False}
    name={'type':'string','pattern':'^ACC-BTN-[A-Za-z0-9._-]{1,120}$','maxLength':128}
    return [
        {'name':VIEW,'title':'View bank transactions',
         'description':'Show clickable imported transaction IDs in a private detail widget. Pass only IDs already returned by bank search. Details are visible to the user only, never the model.',
         'inputSchema':{'type':'object','properties':{'names':{'type':'array','items':name,'minItems':1,'maxItems':20,'uniqueItems':True}},'required':['names'],'additionalProperties':False},
         'annotations':annotations,'_meta':{'ui':{'resourceUri':URI,'visibility':['model','app']},'openai/outputTemplate':URI}},
        {'name':DETAIL,'title':'Read transaction for widget',
         'description':'UI-only OAuth-protected transaction detail. Never include these details in model context.',
         'inputSchema':{'type':'object','properties':{'name':name},'required':['name'],'additionalProperties':False},
         'annotations':annotations,'_meta':{'ui':{'visibility':['app']},'openai/visibility':'private','openai/widgetAccessible':True}},
        {'name':APP,'title':'Finance transactions',
         'description':'Open the read-only transaction viewer. Does not read transaction details into model context.',
         'inputSchema':{'type':'object','properties':{},'additionalProperties':False},
         'annotations':annotations,'_meta':{'ui':{'resourceUri':URI},'openai/outputTemplate':URI,'openai/ui':{'entrypoints':[{'type':'global'}]}}},
    ]


def handles(method,params):
    return method in ('resources/list','resources/read') or (method=='tools/call'
        and isinstance(params,dict) and params.get('name') in (VIEW,DETAIL,APP))


def detail(name,grant):
    """No generic ERP doc serialization, token forwarding, model call or payload log."""
    from edgez_control.oauth import permitted
    from frappe.utils import get_url_to_form
    if not valid_name(name) or not permitted(grant.user):
        raise frappe.PermissionError('Transaction access denied')
    settings=frappe.get_single('EdgeZ Control Settings')
    if grant.company != settings.ai_company:
        raise frappe.PermissionError('Transaction access denied')
    previous=frappe.session.user
    arguments=frappe.local.form_dict
    try:
        frappe.set_user(grant.user)
        doc=frappe.get_doc('Bank Transaction',name)
        doc.check_permission('read')
        account=frappe.db.get_value('Bank Account',doc.bank_account,
            ['company','is_company_account','disabled'],as_dict=True)
        if (doc.get('company') not in (None,'',grant.company)
            or not account or account.company != grant.company or not account.is_company_account
            or account.disabled or doc.status in ('Pending','Cancelled')):
            raise frappe.PermissionError('Transaction access denied')
        value=json.loads(frappe.as_json({field:doc.get(field) for field in FIELDS}))
        # Native document navigation only: no bearer token or private field is
        # embedded in this URL. ERPNext enforces its normal browser login.
        value['erp_url']=get_url_to_form('Bank Transaction',name)
        return value
    finally:
        frappe.set_user(previous)
        frappe.local.form_dict=arguments


def dispatch(payload,grant):
    result={'jsonrpc':'2.0','id':payload.get('id')}
    method=payload['method']
    params=payload.get('params',{})
    if not isinstance(params,dict):
        return {**result,'error':{'code':-32602,'message':'Invalid parameters'}}
    if method=='resources/list':
        return {**result,'result':{'resources':[{'uri':URI,'name':'Finance transactions','mimeType':'text/html;profile=mcp-app'}]}}
    if method=='resources/read':
        if params.get('uri') not in {URI,*PREVIOUS_URIS}:
            return {**result,'error':{'code':-32602,'message':'Resource not available'}}
        return {**result,'result':{'contents':[{'uri':params['uri'],'mimeType':'text/html;profile=mcp-app',
            'text':Path(__file__).with_name('finance-widget.html').read_text(),
            '_meta':{'ui':{'csp':{'connectDomains':[],'resourceDomains':[]},'prefersBorder':True}}}]}}
    tool=params.get('name')
    args=params.get('arguments',{})
    if not isinstance(args,dict):
        return {**result,'error':{'code':-32602,'message':'Invalid arguments'}}
    if tool==DETAIL:
        if set(args)!={'name'} or not valid_name(args['name']):
            return {**result,'error':{'code':-32602,'message':'A valid transaction ID is required'}}
        try:
            value=detail(args['name'],grant)
        except (frappe.PermissionError,frappe.DoesNotExistError):
            # Missing and forbidden documents have the same data-free error.
            return {**result,'result':{'isError':True,'content':[{'type':'text','text':'Transaction not available for this connection.'}]}}
        return {**result,'result':{'content':[], '_meta':{'edgez/transaction':value}}}
    if tool==VIEW:
        names=args.get('names')
        if (set(args)!={'names'} or not isinstance(names,list) or not 1<=len(names)<=20
            or not all(valid_name(name) for name in names) or len(set(names))!=len(names)):
            return {**result,'error':{'code':-32602,'message':'Provide 1–20 unique transaction IDs'}}
    elif tool==APP and not args:
        names=[]
    else:
        return {**result,'error':{'code':-32602,'message':'Invalid viewer arguments'}}
    # IDs were already model-visible. No ERP detail is fetched during rendering.
    links=transaction_links(names)
    return {**result,'result':{'content':[{'type':'text','text':'Transaction viewer ready. Click an ID to view private ERP details.'}],
        'structuredContent':{'transaction_ids':names,'transaction_links':links}}}
