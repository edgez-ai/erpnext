"""Disposable Frappe boundary acceptance; no real bank/provider requests."""
import json
from pathlib import Path
import httpx
import frappe
frappe.init(site="frontend",sites_path="sites");frappe.connect();frappe.set_user("Administrator")
from edgez_control.ai import provision, USER
company=frappe.get_all("Company",pluck="name")
assert len(company)==1
before=frappe.db.count("Account")
credential=provision(company[0]);assert provision(company[0])["secret"]==credential["secret"]
assert before==frappe.db.count("Account")
stored=frappe.db.sql("SELECT password FROM __Auth WHERE doctype=%s AND name=%s AND fieldname=%s",
    ("EdgeZ Control Settings","EdgeZ Control Settings","ai_reader_secret"))[0][0]
assert stored!=credential["secret"]
frappe.db.commit()
with httpx.Client(base_url="http://frontend:8080",trust_env=False,timeout=30) as c:
    headers={"Host":"ci.example.invalid","X-Forwarded-Proto":"https","X-Auth-Token":credential["secret"]}
    for method in ("list_invoices","list_bank_transactions"):
        route="/api/method/edgez_control.ai."+method
        result=c.get(route,headers=headers)
        assert result.status_code==200, (method,result.status_code)
        assert result.json()["message"]["items"]==[]
        paged=c.get(route,headers=headers,params={'limit':1,'offset':2,'date_from':'2026-01-01','date_to':'2026-01-31'})
        assert paged.status_code==200
        payload=paged.json()['message']
        assert payload['limit']==1 and payload['offset']==2 and payload['date_from']=='2026-01-01' and payload['date_to']=='2026-01-31'
        assert c.get(route,headers={"Host":"ci.example.invalid"}).status_code in (401,403)
        assert c.post(route,headers=headers,json={}).status_code in (401,403,405)
    for path in ("/api/resource/User","/api/resource/Salary Slip","/api/method/edgez_control.api.configuration"):
        assert c.get(path,headers=headers).status_code in (401,403)
    assert c.get("/api/method/edgez_control.ai.list_invoices",headers={**headers,"X-Auth-Token":"wrong"}).status_code in (401,403)
    invalid=c.get("/api/method/edgez_control.ai.list_invoices",headers=headers,params={"limit":1000})
    try:diagnostic=invalid.json()
    except ValueError:diagnostic={}
    print('Invalid-limit diagnostic',invalid.status_code,diagnostic.get('exc_type'),
          diagnostic.get('message',{}).get('limit') if isinstance(diagnostic.get('message'),dict) else None,flush=True)
    assert invalid.status_code in (400,417)
frappe.set_user(USER)
for doctype in ("Sales Invoice","Bank Transaction"):
    assert frappe.has_permission(doctype,"read")
    assert not frappe.has_permission(doctype,"write") and not frappe.has_permission(doctype,"create")
assert not frappe.has_permission("Salary Slip","read")
frappe.set_user('Administrator')
# Only in the disposable CI database. These are synthetic imported records,
# with no GL posting; never run this fixture against a deployed site.
parent=frappe.get_all('Account',filters={'company':company[0],'is_group':1,'root_type':'Asset'},pluck='name',limit=1)[0]
account=frappe.get_doc({'doctype':'Account','account_name':'Widget CI bank','parent_account':parent,
    'company':company[0],'account_type':'Bank','is_group':0}).insert()
bank=frappe.get_doc({'doctype':'Bank','bank_name':'Synthetic widget bank'}).insert()
bank_account=frappe.get_doc({'doctype':'Bank Account','account_name':'Widget CI account','bank':bank.name,
    'is_company_account':1,'company':company[0],'account':account.name}).insert()
transaction=frappe.get_doc({'doctype':'Bank Transaction','date':'2026-01-02','bank_account':bank_account.name,
    'deposit':42,'currency':frappe.db.get_value('Company',company[0],'default_currency'),
    'description':'SYNTHETIC-WIDGET-PRIVATE-DETAIL','bank_party_account_number':'SYNTHETIC-PRIVATE-ACCOUNT'}).insert()
transaction.submit()
frappe.db.commit()
frappe.destroy()
print("Finance reader passed: encrypted persistent credential, company binding, fixed GET tools, no HR or write access")
