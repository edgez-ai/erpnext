"""Private invoice/payment review and permission-bound bank reconciliation.

No inference, generic document execution, automatic submission or money transfer.
Financial documents always use the authenticated user's normal ERP permissions.
Only internal operation metadata uses elevated persistence, like OAuth grants.
"""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal,InvalidOperation
from hashlib import sha256
import json
import re
import secrets

import frappe
from frappe.utils import getdate,now_datetime,get_datetime,get_url_to_form

SEARCH='widget-invoice-matches'
PREPARE='widget-prepare-bank-match'
APPLY='widget-apply-bank-match'
LAUNCH='find-invoice-matches'
WRITES={PREPARE,APPLY}
SCOPED={SEARCH,PREPARE,APPLY}
OP='EdgeZ Finance Operation'
INVOICES={'Sales Invoice','Purchase Invoice'}
VOUCHERS=INVOICES|{'Payment Entry','Journal Entry'}


def tools():
    from edgez_control.finance_widget import URI
    name={'type':'string','maxLength':140,'minLength':1}
    definitions=[
        (LAUNCH,'Match invoices to a bank transaction','Open a private invoice/customer and payment matching review. Only the transaction ID goes into model context.',
         {'name':name},['name'],False),
        (SEARCH,'Search private invoice matches','UI-only invoice/customer and posted-voucher matching evidence.',
         {'name':name,'query':{'type':'string','maxLength':120}},['name'],False),
        (PREPARE,'Preview a bank match','UI-only preview. Requires explicit matching consent and current ERP document permissions.',
         {'name':name,'doctype':{'type':'string','enum':sorted(VOUCHERS)},'document_name':name,
          'action':{'type':'string','enum':['reconcile','draft_payment']}},['name','doctype','document_name','action'],True),
        (APPLY,'Apply reviewed bank match','UI-only explicit confirmation: reconcile an existing posted voucher or create an unsubmitted payment draft. Never transfers money or submits payments.',
         {'preview_id':name,'confirmed':{'type':'boolean','const':True}},['preview_id','confirmed'],True),
    ]
    result=[]
    for tool,title,description,properties,required,write in definitions:
        ui={'resourceUri':URI} if tool==LAUNCH else {'visibility':['app']}
        meta={'ui':ui}
        if tool!=LAUNCH:meta.update({'openai/visibility':'private','openai/widgetAccessible':True})
        result.append({'name':tool,'title':title,'description':description,
            'inputSchema':{'type':'object','properties':properties,'required':required,'additionalProperties':False},
            'annotations':{'readOnlyHint':not write,'destructiveHint':False,'idempotentHint':tool!=PREPARE,'openWorldHint':False},'_meta':meta})
    return result


def handles(method,params):
    return method=='tools/call' and isinstance(params,dict) and params.get('name') in {SEARCH,PREPARE,APPLY,LAUNCH}


@contextmanager
def actor(grant):
    from edgez_control.oauth import permitted
    if not permitted(grant.user) or grant.company!=frappe.get_single('EdgeZ Control Settings').ai_company:
        raise frappe.PermissionError('Finance access denied')
    previous=frappe.session.user;arguments=frappe.local.form_dict
    try:
        frappe.set_user(grant.user)
        yield
    finally:
        frappe.set_user(previous);frappe.local.form_dict=arguments


def amount(value,precision=2):
    try:
        number=Decimal(str(value or 0))
        if not number.is_finite():raise ValueError()
        # Add display decimals without rounding away a currency's precision.
        return number.quantize(Decimal(10)**min(number.as_tuple().exponent,-precision))
    except (ValueError,TypeError,InvalidOperation):
        raise frappe.ValidationError('Invalid monetary amount') from None


def transaction(name,grant,write=False,lock=False):
    from edgez_control.finance_widget import valid_name
    if not valid_name(name):raise frappe.PermissionError('Transaction not available')
    doc=frappe.get_doc('Bank Transaction',name,for_update=lock)
    doc.check_permission('write' if write else 'read')
    bank=frappe.get_doc('Bank Account',doc.bank_account)
    bank.check_permission('read')
    if (bank.company!=grant.company or not bank.is_company_account or bank.disabled
        or doc.company not in (None,'',grant.company) or doc.docstatus!=1
        or doc.status in ('Pending','Cancelled') or not bank.account):
        raise frappe.PermissionError('Transaction not available')
    return doc,bank


def target(doctype,name,grant,write=False,lock=False):
    if doctype not in VOUCHERS or not isinstance(name,str) or not 1<=len(name)<=140:
        raise frappe.PermissionError('Document not available')
    doc=frappe.get_doc(doctype,name,for_update=lock)
    doc.check_permission('write' if write else 'read')
    if doc.company!=grant.company or doc.docstatus!=1:
        raise frappe.PermissionError('Document not available')
    return doc


def fingerprint(bank_doc,document):
    # Hash only: private amounts/references are not persisted in the audit row.
    value=[bank_doc.as_dict(),document.as_dict()]
    return sha256(frappe.as_json(value).encode()).hexdigest()


def evidence(bank_doc,row,precision=2):
    remaining=amount(bank_doc.unallocated_amount,precision)
    candidate=amount(row.get('outstanding_amount',row.get('paid_amount')),precision)
    reasons=[];score=0
    if candidate==remaining:reasons.append('Exact remaining amount');score+=40
    normalize=lambda value:re.sub(r'[^a-z0-9]','',str(value or '').casefold())
    narrative=normalize(str(bank_doc.reference_number or '')+' '+str(bank_doc.description or ''))
    if any(len(normalize(ref))>=4 and normalize(ref) in narrative for ref in
           (row.get('name'),row.get('bill_no'),row.get('reference_no'))):
        reasons.append('Reference appears in bank text');score+=40
    party=str(row.get('party_name') or row.get('party') or '')
    words=[word for word in re.findall(r'[a-z0-9]+',party.casefold()) if len(word)>=3]
    if words and any(normalize(word) in narrative for word in words):
        reasons.append('Counterparty text overlaps');score+=15
    if row.get('posting_date') and abs((getdate(bank_doc.date)-getdate(row['posting_date'])).days)<=14:
        reasons.append('Dates within 14 days');score+=5
    return {'rank':score,'evidence':reasons,'exact_amount':candidate==remaining,
        'difference':str(candidate-remaining)}


def posted_candidates(doc,grant):
    from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import get_linked_payments
    start=getdate(doc.date)-timedelta(days=90);end=getdate(doc.date)+timedelta(days=31)
    rows=get_linked_payments(doc.name,document_types=[doctype.lower().replace(' ','_') for doctype in sorted(VOUCHERS)],from_date=str(start),to_date=str(end))
    result=[]
    for row in rows:
        if row.get('doctype') not in VOUCHERS or row.get('currency')!=doc.currency:continue
        if amount(row.get('paid_amount'))<=0:continue
        try:target(row['doctype'],row['name'],grant)
        except frappe.PermissionError:continue
        result.append(row)
    return result


def search(name,query,grant):
    if not isinstance(query,str) or len(query)>120:raise frappe.ValidationError('Search is too long')
    doc,bank=transaction(name,grant)
    invoice_type='Sales Invoice' if amount(doc.deposit)>0 else 'Purchase Invoice'
    party_field='customer' if invoice_type=='Sales Invoice' else 'supplier'
    result=[]
    if frappe.has_permission(invoice_type,'read'):
        filters={'company':grant.company,'docstatus':1,'is_return':0,'currency':doc.currency,
            'outstanding_amount':['>',0],'posting_date':['between',[
                str(getdate(doc.date)-timedelta(days=366)),str(getdate(doc.date)+timedelta(days=31))]]}
        or_filters={field:['like','%'+query+'%'] for field in ('name',party_field,party_field+'_name')} if query else None
        rows=frappe.get_list(invoice_type,filters=filters,or_filters=or_filters,
            fields=['name','posting_date','due_date','currency','grand_total','outstanding_amount',party_field,party_field+'_name']+
                (['bill_no'] if invoice_type=='Purchase Invoice' else []),order_by='posting_date desc',limit_page_length=100)
        for row in rows:
            row=dict(row);row.update(doctype=invoice_type,party=row.pop(party_field),party_name=row.pop(party_field+'_name'),action='draft_payment')
            row.update(evidence(doc,row));row['erp_url']=get_url_to_form(invoice_type,row['name'])
            party_type='Customer' if invoice_type=='Sales Invoice' else 'Supplier'
            if frappe.has_permission(party_type,'read',doc=row['party']):row['party_url']=get_url_to_form(party_type,row['party'])
            result.append(row)
    posted=posted_candidates(doc,grant)
    for row in posted[:100]:
        value={key:row.get(key) for key in ('doctype','name','posting_date','currency','paid_amount','party','reference_no')}
        value.update(action='reconcile',erp_url=get_url_to_form(value['doctype'],value['name']))
        value.update(evidence(doc,value));result.append(value)
    result.sort(key=lambda row:(row['rank'],row['name']),reverse=True)
    return {'transaction':doc.name,'currency':doc.currency,'remaining':str(amount(doc.unallocated_amount)),
        'invoice_type':invoice_type,'candidates':result[:30],'may_have_more':len(result)>30 or len(posted)>100,
        'matching_enabled':'finance.reconcile' in grant.scope.split(),
        'notice':'Suggestions are evidence, not proof. Only exact same-currency amounts are actionable. Unpaid invoices create drafts; review and submit them in ERP before reconciliation.'}


def verify_action(doc,bank,document,action,grant):
    if amount(doc.unallocated_amount)<=0:raise frappe.ValidationError('Transaction is already allocated')
    if action=='reconcile':
        document.check_permission('write')
        rows=[row for row in posted_candidates(doc,grant) if row['doctype']==document.doctype and row['name']==document.name]
        if len(rows)!=1 or amount(rows[0]['paid_amount'])!=amount(doc.unallocated_amount):
            raise frappe.ValidationError('Voucher is no longer an exact match; refresh suggestions')
    elif action=='draft_payment':
        expected='Sales Invoice' if amount(doc.deposit)>0 else 'Purchase Invoice'
        if (document.doctype!=expected or document.is_return or document.currency!=doc.currency
            or amount(document.outstanding_amount)!=amount(doc.unallocated_amount)):
            raise frappe.ValidationError('Invoice is not an exact same-currency outstanding match')
        frappe.has_permission('Payment Entry','create',throw=True)
        party_type='Customer' if expected=='Sales Invoice' else 'Supplier'
        frappe.get_doc(party_type,document.get(party_type.lower())).check_permission('read')
        # Current locking read: two different previews must not create two
        # drafts for the same invoice while its outstanding amount is unchanged.
        existing=frappe.db.sql('''SELECT pe.name FROM `tabPayment Entry` pe
            INNER JOIN `tabPayment Entry Reference` ref ON ref.parent=pe.name
            WHERE pe.docstatus=0 AND pe.company=%s AND ref.reference_doctype=%s
            AND ref.reference_name=%s LIMIT 1 FOR UPDATE''',(grant.company,document.doctype,document.name))
        if existing:raise frappe.ValidationError('An existing payment draft requires ERP review')
    else:raise frappe.ValidationError('Unknown matching action')


def prepare(args,grant):
    doc,bank=transaction(args['name'],grant,write=args['action']=='reconcile')
    document=target(args['doctype'],args['document_name'],grant,write=args['action']=='reconcile')
    verify_action(doc,bank,document,args['action'],grant)
    operation=frappe.get_doc({'doctype':OP,'operation_id':secrets.token_hex(24),'user':grant.user,'company':grant.company,
        'grant':grant.name,'bank_transaction':doc.name,'target_doctype':document.doctype,'target_name':document.name,
        'action':args['action'],'fingerprint':fingerprint(doc,document),'expires_at':now_datetime()+timedelta(minutes=5),'status':'Preview'}).insert(ignore_permissions=True)
    return {'preview_id':operation.name,'transaction':doc.name,'doctype':document.doctype,'document_name':document.name,
        'action':args['action'],'amount':str(amount(doc.unallocated_amount)),'currency':doc.currency,
        'effect':'Save an unsubmitted Payment Entry draft. This does not mark the invoice paid or reconcile the bank transaction.' if args['action']=='draft_payment'
            else 'Allocate the existing posted voucher and update its bank clearance date. No payment is sent.',
        'expires_at':str(operation.expires_at)}


def apply(preview_id,grant):
    if not isinstance(preview_id,str) or not re.fullmatch('[a-f0-9]{48}',preview_id):raise frappe.PermissionError('Invalid preview')
    operation=frappe.get_doc(OP,preview_id,for_update=True)
    if operation.user!=grant.user or operation.company!=grant.company or operation.grant!=grant.name:
        raise frappe.PermissionError('Preview belongs to another connection')
    doc,bank=transaction(operation.bank_transaction,grant,write=operation.action=='reconcile',lock=True)
    document=target(operation.target_doctype,operation.target_name,grant,write=operation.action=='reconcile',lock=True)
    if operation.status=='Applied':
        result=frappe.get_doc(operation.result_doctype,operation.result_name);result.check_permission('read')
        return {'applied':True,'replayed':True,'doctype':result.doctype,'name':result.name,'erp_url':get_url_to_form(result.doctype,result.name),'draft':operation.action=='draft_payment'}
    if get_datetime(operation.expires_at)<=now_datetime() or operation.fingerprint!=fingerprint(doc,document):
        raise frappe.ValidationError('Preview expired or records changed. Refresh and review again.')
    verify_action(doc,bank,document,operation.action,grant)
    if operation.action=='reconcile':
        from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers
        result=reconcile_vouchers(doc.name,json.dumps([{'payment_doctype':document.doctype,'payment_name':document.name,
            'amount':float(amount(doc.unallocated_amount))}]))
    else:
        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
        result=get_payment_entry(document.doctype,document.name,bank_account=bank.account,
            party_amount=float(amount(document.outstanding_amount)),bank_amount=float(amount(doc.unallocated_amount)),reference_date=doc.date)
        if (result.paid_from_account_currency!=doc.currency or result.paid_to_account_currency!=doc.currency
            or amount(result.paid_amount)!=amount(doc.unallocated_amount) or amount(result.received_amount)!=amount(doc.unallocated_amount)):
            raise frappe.ValidationError('Currency conversion, deductions or discounts require ERP review')
        references=result.get('references') or []
        bank_field='paid_to' if amount(doc.deposit)>0 else 'paid_from'
        if (result.docstatus!=0 or result.company!=grant.company or result.get(bank_field)!=bank.account
            or not references or any(row.reference_doctype!=document.doctype or row.reference_name!=document.name for row in references)
            or sum((amount(row.allocated_amount) for row in references),Decimal(0))!=amount(doc.unallocated_amount)
            or result.get('deductions') or result.get('taxes') or amount(result.difference_amount)!=0):
            raise frappe.ValidationError('The generated payment requires native ERP review')
        # The generator selects the company's default Bank Account independently
        # of its GL-account argument. Bind the actual imported account instead.
        result.bank_account=bank.name;result.set_bank_account_data()
        result.posting_date=doc.date;result.reference_date=doc.date;result.reference_no=doc.reference_number or doc.name
        result.insert()  # Normal permissions and validations; NEVER submit here.
    operation.status='Applied';operation.result_doctype=result.doctype;operation.result_name=result.name
    operation.save(ignore_permissions=True)
    return {'applied':True,'replayed':False,'doctype':result.doctype,'name':result.name,
        'erp_url':get_url_to_form(result.doctype,result.name),'draft':operation.action=='draft_payment'}


def dispatch(payload,grant):
    from edgez_control.oauth import SCOPE,RECONCILE_SCOPE,challenge
    from edgez_control.finance_widget import valid_name,transaction_links
    reply={'jsonrpc':'2.0','id':payload.get('id')};params=payload.get('params',{});tool=params.get('name');args=params.get('arguments',{})
    if not isinstance(args,dict):return {**reply,'error':{'code':-32602,'message':'Invalid arguments'}}
    if tool in SCOPED and RECONCILE_SCOPE not in grant.scope.split():
        return {**reply,'result':{'isError':True,'content':[{'type':'text','text':'Approve matching access to continue. ERP permissions still apply.'}],
            '_meta':{'mcp/www_authenticate':[challenge(SCOPE+' '+RECONCILE_SCOPE)]}}}
    schema=next(value['inputSchema'] for value in tools() if value['name']==tool)
    if set(args)-set(schema['properties']) or set(schema['required'])-set(args):
        return {**reply,'error':{'code':-32602,'message':'Invalid arguments'}}
    if tool==LAUNCH:
        if not valid_name(args['name']):return {**reply,'error':{'code':-32602,'message':'Invalid transaction ID'}}
        return {**reply,'result':{'content':[{'type':'text','text':'Open the private widget to review invoice and bank matching.'}],
            'structuredContent':{'transaction_ids':[args['name']],'transaction_links':transaction_links([args['name']])}}}
    savepoint='edgez_finance_matching'
    frappe.db.savepoint(savepoint)
    try:
        with actor(grant):
            if tool==SEARCH:value=search(args['name'],args.get('query',''),grant)
            elif tool==PREPARE:value=prepare(args,grant)
            elif tool==APPLY:
                if args.get('confirmed') is not True:raise frappe.PermissionError('Explicit confirmation required')
                value=apply(args['preview_id'],grant)
            else:raise frappe.PermissionError('Unsupported matching operation')
        # All candidate/preview/result details remain outside model context.
        return {**reply,'result':{'content':[],'_meta':{'edgez/matching':json.loads(frappe.as_json(value))}}}
    except (frappe.PermissionError,frappe.DoesNotExistError):
        frappe.db.rollback(save_point=savepoint)
        return {**reply,'result':{'isError':True,'content':[{'type':'text','text':'The requested record or ERP permission is unavailable.'}]}}
    except frappe.ValidationError:
        frappe.db.rollback(save_point=savepoint)
        return {**reply,'result':{'isError':True,'content':[{'type':'text','text':'Match unavailable or changed. Refresh the review; use ERPNext for partial amounts, fees, currency conversion or approval workflows.'}]}}
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        return {**reply,'result':{'isError':True,'content':[{'type':'text','text':'Matching is unavailable. No action was applied; retry or review in ERPNext.'}]}}
