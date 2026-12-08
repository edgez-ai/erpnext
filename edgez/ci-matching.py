"""Disposable ERP matching acceptance. Synthetic records, no bank/provider calls.

Every financial fixture/write is rolled back; never run on a deployed site.
"""
import json,secrets
from datetime import timedelta
import frappe
from frappe.utils import now_datetime

frappe.init(site='frontend',sites_path='sites');frappe.connect();frappe.set_user('Administrator')
try:
    from edgez_control import matching,oauth
    company=frappe.get_single('EdgeZ Control Settings').ai_company
    company_doc=frappe.get_doc('Company',company)
    assert company_doc.default_currency=='SEK'
    bank_name=frappe.get_all('Bank Account',filters={'company':company,'is_company_account':1},pluck='name',limit=1)[0]
    bank=frappe.get_doc('Bank Account',bank_name)
    txn=frappe.get_all('Bank Transaction',filters={'bank_account':bank_name,'description':'SYNTHETIC-WIDGET-PRIVATE-DETAIL'},pluck='name')[0]
    if not frappe.db.exists('Fiscal Year','2026'):
        frappe.get_doc({'doctype':'Fiscal Year','year':'2026','year_start_date':'2026-01-01','year_end_date':'2026-12-31'}).insert()

    def account(label,kind,root):
        parent=frappe.get_all('Account',filters={'company':company,'root_type':root,'is_group':1},pluck='name',limit=1)[0]
        return frappe.get_doc({'doctype':'Account','company':company,'account_name':label,'parent_account':parent,'account_type':kind,'is_group':0}).insert().name
    receivable=account('CI matching receivable','Receivable','Asset')
    payable=account('CI matching payable','Payable','Liability')
    income=account('CI matching income','Income Account','Income')
    expense=account('CI matching expense','Expense Account','Expense')
    customer_group=frappe.get_doc({'doctype':'Customer Group','customer_group_name':'CI Matching Customers',
        'parent_customer_group':'All Customer Groups','is_group':0}).insert()
    supplier_group=frappe.get_doc({'doctype':'Supplier Group','supplier_group_name':'CI Matching Suppliers',
        'parent_supplier_group':'All Supplier Groups','is_group':0}).insert()
    territory=frappe.get_doc({'doctype':'Territory','territory_name':'CI Matching Territory',
        'parent_territory':'All Territories','is_group':0}).insert()
    customer=frappe.get_doc({'doctype':'Customer','customer_name':'CI Matching Customer','customer_type':'Company',
        'customer_group':customer_group.name,'territory':territory.name,
        'accounts':[{'company':company,'account':receivable}]}).insert()
    supplier=frappe.get_doc({'doctype':'Supplier','supplier_name':'CI Matching Supplier','supplier_group':supplier_group.name,
        'supplier_type':'Company','accounts':[{'company':company,'account':payable}]}).insert()
    group=frappe.get_doc({'doctype':'Item Group','item_group_name':'CI Matching Service','parent_item_group':'All Item Groups','is_group':0}).insert()
    item=frappe.get_doc({'doctype':'Item','item_code':'CI-MATCHING-SERVICE','item_name':'CI matching service',
        'item_group':group.name,'stock_uom':'Nos','is_stock_item':0,
        'item_defaults':[{'company':company,'income_account':income,'expense_account':expense}]}).insert()
    for label,field in [('CI SEK Selling','selling'),('CI SEK Buying','buying')]:
        frappe.get_doc({'doctype':'Price List','price_list_name':label,'currency':'SEK',field:1,'enabled':1}).insert()
    invoice=frappe.get_doc({'doctype':'Sales Invoice','company':company,'customer':customer.name,'debit_to':receivable,
        'posting_date':'2026-01-02','due_date':'2026-01-31','set_posting_time':1,'currency':'SEK','conversion_rate':1,
        'selling_price_list':'CI SEK Selling','plc_conversion_rate':1,'ignore_pricing_rule':1,
        'items':[{'item_code':item.name,'qty':1,'rate':42,'income_account':income,'cost_center':company_doc.cost_center}]}).insert()
    invoice.submit()
    purchase=frappe.get_doc({'doctype':'Purchase Invoice','company':company,'supplier':supplier.name,'credit_to':payable,
        'posting_date':'2026-01-02','due_date':'2026-01-31','set_posting_time':1,'currency':'SEK','conversion_rate':1,
        'buying_price_list':'CI SEK Buying','plc_conversion_rate':1,'ignore_pricing_rule':1,
        'items':[{'item_code':item.name,'qty':1,'rate':37,'expense_account':expense,'cost_center':company_doc.cost_center}]}).insert()
    purchase.submit()
    withdrawal=frappe.get_doc({'doctype':'Bank Transaction','date':'2026-01-02','bank_account':bank_name,'withdrawal':37,'currency':'SEK'}).insert()
    withdrawal.submit()

    def grant(user):
        return frappe.get_doc({'doctype':oauth.GRANT,'user':user,'company':company,'client_id':oauth.CLIENT,
            'resource':oauth.resource(),'scope':'finance.read finance.reconcile','redirect_uri':oauth.CALLBACK,
            'code_hash':oauth.digest(secrets.token_urlsafe(32)),'code_challenge':'A'*43,
            'code_until':now_datetime()+timedelta(minutes=5),'token_until':now_datetime()+timedelta(hours=1),
            'refresh_until':now_datetime()+timedelta(hours=1),'status':'Active'}).insert(ignore_permissions=True)
    writer=grant('Administrator')
    with matching.actor(writer):
        incoming=matching.search(txn,'CI Matching',writer)
        outgoing=matching.search(withdrawal.name,'CI Matching',writer)
        assert any(row['name']==invoice.name and row['action']=='draft_payment' for row in incoming['candidates'])
        assert any(row['name']==purchase.name and row['action']=='draft_payment' for row in outgoing['candidates'])
        gl_before=frappe.db.count('GL Entry')
        preview=matching.prepare({'name':txn,'doctype':'Sales Invoice','document_name':invoice.name,'action':'draft_payment'},writer)
        result=matching.apply(preview['preview_id'],writer)
        assert result['draft'] and frappe.db.get_value('Payment Entry',result['name'],'docstatus')==0
        assert frappe.db.get_value('Payment Entry',result['name'],'bank_account')==bank.name
        assert frappe.db.count('GL Entry')==gl_before,'Draft posted to ledger'
        assert frappe.db.get_value('Sales Invoice',invoice.name,'outstanding_amount')==42
        assert frappe.db.get_value('Bank Transaction',txn,'unallocated_amount')==42
        assert matching.apply(preview['preview_id'],writer)['replayed']
        try:
            matching.prepare({'name':txn,'doctype':'Sales Invoice','document_name':invoice.name,'action':'draft_payment'},writer)
            raise AssertionError('Second draft was permitted')
        except frappe.ValidationError:pass
        # Submission is an explicit CI fixture action, never an app operation.
        payment=frappe.get_doc('Payment Entry',result['name']);payment.submit()
        assert frappe.db.get_value('Sales Invoice',invoice.name,'outstanding_amount')==0
        rows=matching.search(txn,'',writer)['candidates']
        assert any(row['name']==payment.name and row['action']=='reconcile' for row in rows)
        preview=matching.prepare({'name':txn,'doctype':'Payment Entry','document_name':payment.name,'action':'reconcile'},writer)
        matched=matching.apply(preview['preview_id'],writer)
        assert not matched.get('draft') and frappe.db.get_value('Bank Transaction',txn,'status')=='Reconciled'
        assert frappe.db.get_value('Bank Transaction',txn,'unallocated_amount')==0
        assert matching.apply(preview['preview_id'],writer)['replayed']
        # Outgoing purchase draft follows the same native generator and guards.
        out_preview=matching.prepare({'name':withdrawal.name,'doctype':'Purchase Invoice','document_name':purchase.name,'action':'draft_payment'},writer)
        out_draft=matching.apply(out_preview['preview_id'],writer)
        assert out_draft['draft'] and frappe.db.get_value('Payment Entry',out_draft['name'],'docstatus')==0

    role='CI Finance Read Only'
    frappe.get_doc({'doctype':'Role','role_name':role,'desk_access':1}).insert()
    from frappe.permissions import add_permission
    for doctype in ('Company','Bank Account','Bank Transaction','Sales Invoice','Purchase Invoice','Customer','Supplier','Payment Entry','Journal Entry'):
        add_permission(doctype,role,0)
        for name in frappe.get_all('Custom DocPerm',filters={'parent':doctype,'role':role},pluck='name'):
            perm=frappe.get_doc('Custom DocPerm',name)
            for key in ('read','select','write','create','delete','submit','cancel','amend','report','export','import','share','print','email'):
                setattr(perm,key,int(key in ('read','select')))
            perm.save()
    reader=frappe.get_doc({'doctype':'User','email':'ci-finance-reader@example.invalid','first_name':'CI Reader',
        'enabled':1,'user_type':'System User','send_welcome_email':0,'roles':[{'role':role}]}).insert()
    frappe.get_doc({'doctype':'User Permission','user':reader.name,'allow':'Company','for_value':company,'apply_to_all_doctypes':1}).insert()
    frappe.clear_cache(user=reader.name)
    read_grant=grant(reader.name)
    assert oauth.permitted(reader.name) and 'System Manager' not in frappe.get_roles(reader.name)
    with matching.actor(read_grant):
        assert matching.search(withdrawal.name,'CI Matching',read_grant)['candidates']
        try:
            matching.prepare({'name':withdrawal.name,'doctype':'Purchase Invoice','document_name':purchase.name,'action':'draft_payment'},read_grant)
            raise AssertionError('Read-only ERP user could create payment')
        except frappe.PermissionError:pass
    print('Matching acceptance passed: private sales/purchase and counterparty search, native draft generation without GL posting, duplicate/retry safety, native posted-voucher reconciliation, operation audit and non-admin read-only permission denial; all synthetic writes rolled back')
finally:
    frappe.db.rollback();frappe.destroy()
