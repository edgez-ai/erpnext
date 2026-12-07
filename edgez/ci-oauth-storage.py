"""Owner-side acceptance of digest-only OAuth persistence after isolated HTTP tests."""
import re,frappe
frappe.init(site='frontend',sites_path='sites');frappe.connect();frappe.set_user('Administrator')
rows=frappe.get_all('EdgeZ OAuth Grant',fields=['name','code_hash','token_hash','status','resource','company'])
assert len(rows)==2 and all(r.status=='Revoked' for r in rows)
assert all(re.fullmatch('[a-f0-9]{64}',r.code_hash) and re.fullmatch('[a-f0-9]{64}',r.token_hash) for r in rows)
refresh=frappe.get_all('EdgeZ OAuth Refresh',fields=['token_hash','used'])
assert len(refresh)==4 and all(re.fullmatch('[a-f0-9]{64}',r.token_hash) for r in refresh)
assert frappe.db.count('OAuth Bearer Token')==0,'Finance tokens must not enter the general ERP OAuth store'
# Verify authentication versus authorization failures without creating grants,
# changing users, touching company permissions or calling the private gateway.
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from frappe.utils import now_datetime
from edgez_control import oauth
settings=frappe.get_single('EdgeZ Control Settings')
base=dict(status='Active',resource=oauth.resource(),scope=oauth.SCOPE,
    refresh_until=now_datetime()+timedelta(days=1),token_until=now_datetime()+timedelta(hours=1),
    company=settings.ai_company,user='Administrator')
with patch.object(frappe,'get_request_header',return_value='Bearer synthetic-boundary-test'):
    for changes,expected in [({},200),({'status':'Revoked'},401),
        ({'resource':'https://other.invalid/mcp'},401),({'token_until':now_datetime()-timedelta(seconds=1)},401),
        ({'refresh_until':now_datetime()-timedelta(seconds=1)},401),({'user':'Guest'},403),
        ({'company':'Unassigned Company'},403)]:
        with patch.object(oauth,'lookup',return_value=SimpleNamespace(**{**base,**changes})):
            assert oauth.connection()[1]==expected
payload={'jsonrpc':'2.0','id':99,'method':'tools/call','params':{'name':'list-bank-transactions','arguments':{'limit':1}}}
with patch.object(frappe,'request',SimpleNamespace(get_json=lambda **kw:payload)):
    for status in (401,403,503):
        with patch.object(oauth,'connection',return_value=(None,status)):
            reply=oauth.mcp();body=reply.get_json()
            if status==401:
                assert reply.status_code==200 and body['result']['isError']
                assert body['result']['_meta']['mcp/www_authenticate']==[oauth.challenge()]
                assert 'structuredContent' not in body['result']
            else:
                assert reply.status_code==status and 'result' not in body
                assert 'WWW-Authenticate' not in reply.headers
frappe.destroy()
print('OAuth storage verified: digest-only codes/access/refresh, no general ERP bearer tokens, both grants revoked')
